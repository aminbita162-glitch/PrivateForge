"""In-memory twins of the RAG stores (unit tests; the SQL is covered in tests/chat)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.services.rag.embedding import FAKE, EmbeddingModel
from app.services.rag.store import SealedText
from app.workers.encoder import FakeEncoder


@dataclass
class MemoryVectorStore:
    """VectorStore protocol: which rows exist, and the model and vector of each."""

    chunks: dict[uuid.UUID, list[SealedText]] = field(default_factory=dict)
    memory: list[SealedText] = field(default_factory=list)
    vectors: dict[uuid.UUID, tuple[str, bytes]] = field(default_factory=dict)

    def _stale(self, rows: list[SealedText], model: str) -> list[SealedText]:
        return [row for row in rows if self.vectors.get(row.id, ("", b""))[0] != model]

    async def stale_documents(self, model: str, limit: int) -> list[uuid.UUID]:
        return [key for key, rows in self.chunks.items() if self._stale(rows, model)][:limit]

    async def stale_chunks(
        self, document_id: uuid.UUID, model: str, limit: int
    ) -> list[SealedText]:
        return self._stale(self.chunks.get(document_id, []), model)[:limit]

    async def stale_memory(self, model: str, limit: int) -> list[SealedText]:
        return self._stale(self.memory, model)[:limit]

    async def set_chunk_vectors(self, model: str, vectors: Mapping[uuid.UUID, bytes]) -> None:
        self.vectors |= {key: (model, raw) for key, raw in vectors.items()}

    async def set_memory_vectors(self, model: str, vectors: Mapping[uuid.UUID, bytes]) -> None:
        await self.set_chunk_vectors(model, vectors)


class FakeQuestions:
    """Questions protocol without a worker."""

    model: EmbeddingModel = FAKE

    def __init__(self) -> None:
        self.available = True

    async def vector(self, text: str) -> bytes | None:
        return FakeEncoder().encode([text], question=True)[0] if self.available else None
