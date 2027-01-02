"""A chat service over in-memory stores, the mock provider and manual time."""

from __future__ import annotations

import io
import json
import os
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, TypedDict, Unpack

import pytest

from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.core.logging import configure_logging
from app.db.uuid7 import new_id
from app.services.chat.events import EventSource
from app.services.chat.service import ChatParts, ChatService, SendRequest
from app.services.chat.store import MessageRecord
from app.services.chat.tree import ParentChoice
from app.services.files.attachments import ImageMode
from app.services.providers.base import DomainEvent, Done, Payload, TextDelta
from app.services.providers.mock import MockProvider
from app.services.providers.registry import ProviderRegistry
from app.services.rag.index import IndexKeeper
from app.services.rag.retrieval import Retriever
from app.services.usage.budget import BudgetService
from tests.chat.fakes import MemoryChatStore
from tests.core.crypto.fakes import MemoryKeyStore
from tests.privacy.fakes import PrivacyWorld
from tests.rag.fakes import FakeQuestions, MemoryRagStore
from tests.timing import ManualTime
from tests.usage.fakes import MemoryBudgetStore, MemoryProfileStore

USER = uuid.UUID(int=77)


@dataclass(frozen=True)
class Seen:
    """One parsed SSE event."""

    seq: int
    name: str
    data: dict[str, Any]


def parse(raw: bytes) -> list[Seen]:
    """Parse complete SSE frames; comments are ignored."""
    found: list[Seen] = []
    for frame in raw.decode().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.split("\n") if line and line[0] != ":")
        if fields:
            found.append(Seen(int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return found


async def read_all(source: EventSource) -> list[Seen]:
    raw = b"".join([frame async for frame in source.frames()])
    source.close()
    return parse(raw)


def text_of(events: Sequence[Seen]) -> str:
    return "".join(event.data["delta"] for event in events if event.name == "token")


def status_of(events: Sequence[Seen]) -> str:
    assert events[-1].name == "message.end"
    return str(events[-1].data["status"])


class ListProvider(MockProvider):
    """Delivers given events; `hold` keeps the upstream open until it is closed.

    Before the events numbered in `pauses` it waits 300 ms.
    """

    def __init__(
        self,
        events: Sequence[DomainEvent] = (),
        *,
        hold: bool = False,
        pauses: Collection[int] = (),
    ) -> None:
        super().__init__("test")
        self.events = list(events)
        self.hold = hold
        self.pauses = pauses

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        self.calls += 1
        self.payloads.append(payload)
        self.active += 1
        try:
            for number, event in enumerate(self.events):
                if number in self.pauses:
                    await self._sleep(0.3)
                yield event
            if self.hold:
                await self._sleep(10**6)
            yield Done()
        finally:
            self.active -= 1


def deltas(*texts: str) -> list[DomainEvent]:
    return [TextDelta(text) for text in texts]


class SendOptions(TypedDict, total=False):
    """Fields of SendRequest besides the content."""

    key: str
    parent: ParentChoice
    model_profile_id: uuid.UUID
    regenerate: bool
    attachments: tuple[uuid.UUID, ...]
    image_mode: ImageMode
    authorize_override: Callable[[], Awaitable[None]]
    record_usage: Callable[[int, int], None]


@dataclass
class Chat:
    service: ChatService
    store: MemoryChatStore
    budget_store: MemoryBudgetStore
    profiles: MemoryProfileStore
    registry: ProviderRegistry
    time: ManualTime
    keys: KeyService
    logs: io.StringIO
    privacy: PrivacyWorld
    rag: MemoryRagStore
    sent: list[uuid.UUID] = field(default_factory=list)

    @property
    def mock(self) -> MockProvider:
        assert self.registry.mock is not None
        return self.registry.mock

    def use(self, provider: ListProvider) -> ListProvider:
        provider._sleep = self.time.sleep
        self.registry.mock = provider
        return provider

    async def conversation(self, sensitivity: str = "SENSITIVE") -> uuid.UUID:
        view = await self.service.conversations.create(
            USER, title=None, sensitivity=sensitivity, profile_id=None
        )
        return view.row.id

    async def open(
        self, conversation: uuid.UUID, content: str = "hello", **options: Unpack[SendOptions]
    ) -> EventSource:
        options.setdefault("key", f"key-{new_id()}")
        request = SendRequest(content=content, **options)
        return await self.service.send(USER, conversation, request)

    async def ask(
        self, conversation: uuid.UUID, content: str = "hello", **options: Unpack[SendOptions]
    ) -> list[Seen]:
        return await read_all(await self.open(conversation, content, **options))

    def answer(self) -> MessageRecord:
        """The newest assistant message."""
        return [m for m in self.store.message_rows.values() if m.role == "assistant"][-1]

    def content(self, row: MessageRecord) -> str:
        return self.service.vault.content(row)

    def idle(self) -> bool:
        """Nothing is held after the streams ended."""
        return (
            self.service.active_streams == 0
            and not self.store.locked
            and self.budget_store.reserved <= {Decimal(0)}
            and self.mock.active == 0
        )


def at(parent: uuid.UUID | None) -> ParentChoice:
    return ParentChoice(given=True, id=parent)


@pytest.fixture
async def chat() -> AsyncIterator[Chat]:
    time = ManualTime()
    logs = io.StringIO()
    configure_logging(stream=logs, clock=time)
    keys = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    store, budget_store, profiles = MemoryChatStore(), MemoryBudgetStore(), MemoryProfileStore()
    registry = ProviderRegistry(Settings(env="test"))
    privacy = PrivacyWorld(store, clock=time)
    rag = MemoryRagStore(store)
    retriever = Retriever(rag, IndexKeeper(rag, keys, 32 << 20), keys, FakeQuestions())
    service = ChatService(
        ChatParts(
            store=store,
            profiles=profiles,
            budget=BudgetService(budget_store, time, Decimal(1000)),
            keys=keys,
            registry=registry,
            gateway=privacy.gateway(keys),
            clock=time,
            sleep=time.sleep,
            jitter=lambda: 0.0,
            new_id=new_id,
            retriever=retriever,
        )
    )
    yield Chat(service, store, budget_store, profiles, registry, time, keys, logs, privacy, rag)
    await service.shutdown()
    keys.lock()
