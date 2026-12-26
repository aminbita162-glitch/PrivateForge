"""The logged-in browser of tests/chat_api with dual control over in-memory stores."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx
import pytest

from app.db.uuid7 import new_id
from app.services.files.jobs import JobSender
from app.services.operations.model import COOLDOWN, PHRASES, Kind
from app.services.operations.service import DualControl
from app.services.operations.work import ContentPurger
from app.services.usersettings import UserSettingsService
from tests.auth.conftest import Login, World
from tests.chat_api import conftest as chat_api
from tests.chat_api.conftest import Site
from tests.files.fakes import MemoryJobQueue
from tests.operations.fakes import MemoryOperationStore, OfflineKey

world = chat_api.world
ready = chat_api.ready
login = chat_api.login
site = chat_api.site


class MemoryContent:
    """Removes the conversations of the chat store; the SQL twin is in tests/chat."""

    def __init__(self, site: Site) -> None:
        self._store = site.store
        self.purged: list[uuid.UUID] = []

    async def conversation_ids(self, user_id: uuid.UUID) -> list[uuid.UUID]:
        return [row.id for row in await self._store.conversations(user_id)]

    async def purge_content(self, user_id: uuid.UUID, actor: uuid.UUID | None) -> dict[str, int]:
        assert actor == user_id
        self.purged.append(user_id)
        for conversation_id in await self.conversation_ids(user_id):
            await self._store.purge_conversation(conversation_id, user_id)
        return {}


@dataclass
class Office:
    site: Site
    control: DualControl
    store: MemoryOperationStore
    key: OfflineKey
    content: MemoryContent
    jobs: MemoryJobQueue
    relogin: Login

    @property
    def world(self) -> World:
        return self.site.world

    async def request(
        self, kind: Kind = Kind.GLOBAL_PURGE, params: dict[str, object] | None = None
    ) -> httpx.Response:
        await self.site.reauth("dual_control")
        body = {"kind": kind.value, "params": params or {}, "confirmation": PHRASES[kind]}
        return await self.site.browser.post("/admin/operations", body)

    async def cooled(self, kind: Kind, params: dict[str, object] | None = None) -> str:
        """A request whose cooldown is over; the session did not live that long."""
        reply = await self.request(kind, params)
        assert reply.status_code == 201
        self.world.clock.advance(COOLDOWN.total_seconds())
        await self.relogin(self.site.browser)
        return str(reply.json()["id"])

    async def execute(
        self, operation: str, params: dict[str, object] | None = None, signature: str = ""
    ) -> httpx.Response:
        await self.site.reauth("dual_control")
        signed = signature or self.key.sign(self.store.rows[uuid.UUID(operation)].message)
        body = {"params": params or {}, "signature": signed}
        return await self.site.browser.post(f"/admin/operations/{operation}/execute", body)


@pytest.fixture
async def office(site: Site, login: Login) -> Office:
    settings = site.privacy.settings
    assert isinstance(settings, UserSettingsService)
    key, store, jobs = OfflineKey(), MemoryOperationStore(), MemoryJobQueue()
    await settings.set_offline_key(site.world.user().id, key.public.text)
    clock, keys, content = site.world.clock, settings.keys, MemoryContent(site)
    control = DualControl(store, settings, store, clock, new_id)
    site.app.state.operations = control
    sender = JobSender(jobs, keys, clock, new_id)
    site.app.state.content_purger = ContentPurger(content, sender, keys)
    return Office(site, control, store, key, content, jobs, login)
