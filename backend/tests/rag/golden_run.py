"""Runs the golden set through the production retriever (Phase 13 D10).

The unit test uses the fake encoder; tests/corpora/rag_eval.py uses the real model (nightly job
and the owner's own set). Only the storage is a twin, ranking and filtering are the real ones.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.core.crypto.registry import KeyService
from app.services.rag.index import IndexKeeper
from app.services.rag.retrieval import Asked, Retriever
from app.workers.encoder import Encoder
from tests.core.crypto.fakes import MemoryKeyStore
from tests.rag.fakes import FakeQuestions, MemoryRagStore, StoredDocument

_USER = uuid.UUID(int=1)


class Note(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def text(self) -> str: ...


@dataclass(frozen=True)
class Answers:
    """Ids of the notes that were found for each question, best first."""

    found: list[list[str]]


async def answers(encoder: Encoder, notes: Sequence[Note], questions: Sequence[str]) -> Answers:
    keys = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    store = MemoryRagStore(encoder=encoder)
    for note in notes:
        document = StoredDocument(uuid.uuid4(), _USER)
        await store.add_document(keys, document, note.id, [note.text])
    index = IndexKeeper(store, keys, 64 << 20)
    retriever = Retriever(store, index, keys, FakeQuestions(encoder))
    found: list[list[str]] = []
    for question in questions:
        sources = await retriever.find(Asked(_USER, uuid.UUID(int=2), None, question))
        found.append([str(source.label).split(" ", 1)[0] for source in sources])
    keys.lock()
    return Answers(found)
