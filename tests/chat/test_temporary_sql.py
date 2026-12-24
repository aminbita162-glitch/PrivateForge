"""A temporary chat leaves nothing in PostgreSQL and on no disk (Phase 13 D7 gate).

The file goes over the real socket through the real worker code and its sandbox process. Run by
`scripts/net.sh db`.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from worker_child import processor

from app.core.clock import FrozenClock, SystemClock
from app.db.models import metadata
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.temporary.service import IDLE_S, TemporaryChat, TemporaryChats, TemporaryParts
from app.services.temporary.worker import SocketFileWorker
from app.workers.sandbox import run_sandboxed
from app.workers.tempfiles import FileServer
from chat_env import Env, running_env

#: What a temporary chat may add: numbers without content and without its id.
ALLOWED = {"egress_audit", "usage_ledger", "budget_state"}
MARK = "zanzibar-heliotrope"


@dataclass
class Desk:
    env: Env
    chats: TemporaryChats
    directory: Path
    user: uuid.UUID

    async def counts(self) -> dict[str, int]:
        found = {}
        async with self.env.owner.connect() as conn:
            for name, table in metadata.tables.items():
                query = select(func.count()).select_from(table)
                found[name] = int((await conn.execute(query)).scalar_one())
        return found

    async def dump(self) -> str:
        """Every value of every row as text."""
        parts = []
        async with self.env.owner.connect() as conn:
            for table in metadata.tables.values():
                parts += [repr(tuple(row)) for row in await conn.execute(select(table))]
        return "\n".join(parts)


@pytest_asyncio.fixture
async def desk(tmp_path: Path) -> AsyncIterator[Desk]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as env:
        socket = tmp_path / "files.sock"
        server = FileServer(
            socket,
            lambda vault, documents: processor(
                env.engine, vault, lambda _: "text/plain", run_sandboxed, documents
            ),
            SystemClock(),
            new_id,
        )
        await server.start()
        directory = tmp_path / "temporary"
        chats = TemporaryChats(
            TemporaryParts(
                chat=env.chat._parts,
                directory=directory,
                worker=SocketFileWorker(socket),
                detector=lambda _: "text/plain",
            )
        )
        yield Desk(env, chats, directory, (await env.user()).id)
        await chats.close()
        await server.stop()


async def used(desk: Desk) -> TemporaryChat:
    """A chat with a file, a question about it and an answer."""
    view = await desk.chats.create(desk.user, title=MARK, sensitivity="PUBLIC", profile_id=None)
    world = desk.chats.find(desk.user, [view.row.id])
    assert world is not None
    file = await world.files.upload(
        user_id=desk.user,
        conversation_id=view.row.id,
        original_name=f"{MARK}.txt",
        content=f"the {MARK} blooms in winter".encode(),
    )
    await asyncio.gather(*world.files._tasks)
    assert (await world.files.status(desk.user, file.id)).parse_status == "COMPLETED"
    request = SendRequest(
        key=f"key-{new_id()}", content=f"when does {MARK} bloom?", attachments=(file.id,)
    )
    async for _ in (await world.chat.send(desk.user, view.row.id, request)).frames():
        pass
    return world


async def test_no_row_and_no_file_is_left(desk: Desk) -> None:
    before = await desk.counts()
    world = await used(desk)
    mock = desk.env.chat._parts.registry.mock
    assert mock is not None
    assert "blooms in winter" in mock.payloads[-1].turns[-1].content
    after = await desk.counts()
    changed = {name for name, number in after.items() if number != before[name]}
    assert changed <= ALLOWED
    assert after["egress_audit"] == before["egress_audit"] + 1
    dump = await desk.dump()
    ids = [world.conversation_id, *world.store.message_rows, *world.file_store.rows]
    assert not [item for item in (MARK, *map(str, ids)) if item in dump]
    assert (
        await desk.env.scalar("SELECT count(*) FROM egress_audit WHERE conversation_id IS NULL")
        == 1
    )
    # The TTL: thirty minutes without a request.
    clock = FrozenClock(SystemClock().now())
    desk.chats._clock = clock
    world.used_at = clock.monotonic()
    clock.advance(IDLE_S)
    await desk.chats.sweep()
    assert (len(desk.chats), list(desk.directory.iterdir())) == (0, [])
    assert await desk.counts() == after


async def test_the_egress_chain_stays_intact(desk: Desk) -> None:
    await used(desk)
    where = await desk.env.chat.conversations.create(
        desk.user, title=None, sensitivity="PUBLIC", profile_id=None
    )
    request = SendRequest(key=f"key-{new_id()}", content="hello")
    async for _ in (await desk.env.chat.send(desk.user, where.row.id, request)).frames():
        pass
    report = await desk.env.app.state.egress.page(10)
    assert report.report.ok
    assert (report.report.checked, report.report.detached) == (1, 1)
