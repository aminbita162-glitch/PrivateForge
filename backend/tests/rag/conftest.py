"""An unlocked key service and a retriever over in-memory stores."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest

from app.core.clock import FrozenClock
from app.core.crypto.registry import KeyService
from app.services.files.jobs import JobSender
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.ruleset import default_ruleset
from app.services.rag.index import IndexKeeper
from app.services.rag.memory import MemoryService
from app.services.rag.retrieval import Asked, Retriever, Source
from tests.core.crypto.fakes import MemoryKeyStore
from tests.files.fakes import MemoryJobQueue
from tests.privacy.fakes import inline_redactor
from tests.rag.fakes import FakeQuestions, MemoryRagStore, StoredDocument

ME, CHAT = uuid.UUID(int=1), uuid.UUID(int=50)


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()


@dataclass
class Library:
    keys: KeyService
    clock: FrozenClock
    max_bytes: int = 64 << 20
    store: MemoryRagStore = field(default_factory=MemoryRagStore)
    questions: FakeQuestions = field(default_factory=FakeQuestions)
    queue: MemoryJobQueue = field(default_factory=MemoryJobQueue)

    def __post_init__(self) -> None:
        self.index = IndexKeeper(self.store, self.keys, self.max_bytes)
        self.retriever = Retriever(self.store, self.index, self.keys, self.questions)
        self.memory = MemoryService(
            store=self.store,
            index=self.index,
            keys=self.keys,
            redactor=inline_redactor(PrivacyEngine(default_ruleset())),
            jobs=JobSender(self.queue, self.keys, self.clock, uuid.uuid4),
            clock=self.clock,
            new_id=uuid.uuid4,
        )

    async def document(
        self,
        title: str,
        *texts: str,
        project: uuid.UUID | None = None,
        conversation: uuid.UUID | None = None,
    ) -> uuid.UUID:
        row = StoredDocument(uuid.uuid4(), ME, conversation, project)
        await self.store.add_document(self.keys, row, title, texts)
        return row.id

    async def find(self, text: str, project: uuid.UUID | None = None) -> list[Source]:
        return await self.retriever.find(Asked(ME, CHAT, project, text))


@pytest.fixture
def library(keys: KeyService, clock: FrozenClock) -> Library:
    return Library(keys, clock)
