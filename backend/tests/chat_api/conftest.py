"""The auth fixtures plus chat services over in-memory stores."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from starlette.types import Message

from app.api.deps import CSRF_HEADER
from app.core.config import Settings
from app.db.uuid7 import new_id
from app.main import ChatStores, install_chat
from app.services.chat.service import ChatService
from app.services.files.jobs import JobSender
from app.services.providers.mock import MockProvider
from app.services.providers.registry import ProviderRegistry
from app.services.usage.budget import BudgetService
from app.services.usersettings import UserSettingsService
from tests.auth import conftest as auth
from tests.auth.conftest import ORIGIN, Browser, Login, World
from tests.chat.conftest import ListProvider
from tests.chat.fakes import MemoryChatStore
from tests.files.fakes import MemoryJobQueue
from tests.privacy.fakes import MemoryEgressPages, PrivacyWorld
from tests.projects.desk import ProjectDesk
from tests.rag.fakes import FakeQuestions, MemoryRagStore
from tests.usage.fakes import MemoryBudgetStore, MemoryProfileStore
from tests.voice.fakes import MemorySettings

world = auth.world
ready = auth.ready
login = auth.login


@dataclass
class Site:
    """A logged-in browser and the services behind it."""

    world: World
    browser: Browser
    chat: ChatService
    budget: BudgetService
    store: MemoryChatStore
    budget_store: MemoryBudgetStore
    privacy: PrivacyWorld
    projects: ProjectDesk

    @property
    def app(self) -> FastAPI:
        return self.world.app

    @property
    def registry(self) -> ProviderRegistry:
        return self.chat._parts.registry

    @property
    def mock(self) -> MockProvider:
        assert self.registry.mock is not None
        return self.registry.mock

    def use(self, provider: ListProvider) -> ListProvider:
        self.registry.mock = provider
        return provider

    async def conversation(self, **body: object) -> str:
        reply = await self.browser.post("/conversations", body)
        assert reply.status_code == 201
        return str(reply.json()["id"])

    async def send(
        self, conversation: str, body: dict[str, object], **headers: str
    ) -> httpx.Response:
        merged = {"Idempotency-Key": f"key-{new_id()}", **headers}
        path = f"/conversations/{conversation}/messages"
        return await self.browser.send("POST", path, body, headers={**merged})

    async def reauth(self, scope: str = "budget_override") -> None:
        body = {
            "password": self.world.password,
            "totp_code": self.world.code(),
            "scope": scope,
        }
        assert (await self.browser.post("/auth/reauth", body)).status_code == 200
        self.world.clock.advance(30)


@pytest.fixture
async def site(ready: World, login: Login, tmp_path: Path) -> AsyncIterator[Site]:
    store, budget_store = MemoryChatStore(), MemoryBudgetStore()
    privacy = PrivacyWorld(store)
    privacy.settings = UserSettingsService(MemorySettings(), ready.app.state.key_manager.keys)
    rag, profiles = MemoryRagStore(store), MemoryProfileStore()
    install_chat(
        ready.app,
        Settings(env="test", monthly_budget_usd=Decimal(1000)),
        ready.clock,
        ChatStores(
            chat=store,
            profiles=profiles,
            budget=budget_store,
            gateway=privacy.gateway,
            egress=lambda _: MemoryEgressPages(),
            search=rag,
            questions=FakeQuestions(),
            memory=rag,
            jobs=lambda keys: JobSender(MemoryJobQueue(), keys, ready.clock, new_id),
        ),
    )
    chat, budget = ready.app.state.chat, ready.app.state.budget
    assert isinstance(chat, ChatService)
    assert isinstance(budget, BudgetService)
    desk = ProjectDesk(
        chat._parts.keys,
        ready.clock,
        tmp_path,
        store,
        profiles,
        chat.redactor,
        rag,
        ready.app.state.index,
    )
    ready.app.state.projects = desk.service
    yield Site(ready, await login(), chat, budget, store, budget_store, privacy, desk)
    await chat.shutdown()


@dataclass
class Wire:
    """One request on the ASGI level: chunks arrive as they are sent, the client can leave."""

    task: asyncio.Task[None]
    messages: list[dict[str, Any]]
    left: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def body(self) -> bytes:
        return b"".join(item.get("body", b"") for item in self.messages)


async def connect(site: Site, path: str, body: dict[str, object]) -> Wire:
    http = site.browser.http
    headers = {
        "host": "pf.test",
        "origin": ORIGIN,
        "user-agent": http.headers["user-agent"],
        "content-type": "application/json",
        "idempotency-key": f"key-{new_id()}",
        CSRF_HEADER.lower(): site.browser.csrf,
        "cookie": "; ".join(f"{name}={value}" for name, value in http.cookies.items()),
    }
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": f"/api/v1{path}",
        "raw_path": f"/api/v1{path}".encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(name.encode(), value.encode()) for name, value in headers.items()],
        "client": ("203.0.113.7", 1234),
        "server": ("pf.test", 443),
    }
    left = asyncio.Event()
    pending = [{"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}]
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        if pending:
            return pending.pop()
        await left.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        messages.append(dict(message))

    return Wire(asyncio.create_task(site.app(scope, receive, send)), messages, left)
