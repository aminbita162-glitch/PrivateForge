"""Temporary chats next to an ordinary chat service, with a worker that the test plays."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from app.services.temporary.service import TemporaryChat, TemporaryChats, TemporaryParts
from app.services.temporary.worker import Processed
from tests.chat.conftest import USER, Chat
from tests.chat.conftest import chat as _chat

chat = _chat


@dataclass
class StubWorker:
    result: Processed | Exception = field(
        default_factory=lambda: Processed("CLEAN", "COMPLETED", chunks=[("roses", {"page": 1})])
    )
    seen: list[tuple[str, str, bytes]] = field(default_factory=list)
    #: Cleared to hold the answer back.
    go: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        self.go.set()

    async def process(self, name: str, mime: str, content: bytes) -> Processed:
        self.seen.append((name, mime, content))
        await self.go.wait()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@dataclass
class Desk:
    chat: Chat
    chats: TemporaryChats
    worker: StubWorker
    directory: Path
    mime: str = "text/plain"

    async def open(self, sensitivity: str = "PUBLIC") -> TemporaryChat:
        view = await self.chats.create(USER, title=None, sensitivity=sensitivity, profile_id=None)
        world = self.chats.find(USER, [view.row.id])
        assert world is not None
        return world

    async def upload(self, world: TemporaryChat, content: bytes = b"roses") -> uuid.UUID:
        view = await world.files.upload(
            user_id=USER,
            conversation_id=world.conversation_id,
            original_name="plan.txt",
            content=content,
        )
        return view.id

    async def settled(self, world: TemporaryChat) -> None:
        await asyncio.gather(*world.files._tasks)

    def left(self) -> list[Path]:
        return [path for path in self.directory.rglob("*") if path.is_file()]


@pytest.fixture
async def desk(chat: Chat, tmp_path: Path) -> AsyncIterator[Desk]:
    worker, directory = StubWorker(), tmp_path / "temporary"
    found = Desk(chat, None, worker, directory)  # type: ignore[arg-type]
    found.chats = TemporaryChats(
        TemporaryParts(
            chat=chat.service._parts,
            directory=directory,
            worker=worker,
            detector=lambda _: found.mime,
        )
    )
    yield found
    await found.chats.close()
