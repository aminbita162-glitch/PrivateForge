"""Stored vectors and the rows they belong to (C9). SQL in app.db.vectorstore."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.core.crypto.columns import Sealed


@dataclass(frozen=True)
class SealedText:
    """A chunk or a memory item. `conversation_id`: the key scope, None is the global key."""

    id: uuid.UUID
    text_enc: Sealed
    conversation_id: uuid.UUID | None = None


class VectorStore(Protocol):
    """Worker side: rows without a vector of `model`, and the vectors for them."""

    async def stale_documents(self, model: str, limit: int) -> list[uuid.UUID]:
        """Finished documents with at least one chunk without a vector of this model."""
        ...

    async def stale_chunks(
        self, document_id: uuid.UUID, model: str, limit: int
    ) -> list[SealedText]: ...

    async def stale_memory(self, model: str, limit: int) -> list[SealedText]: ...

    async def set_chunk_vectors(self, model: str, vectors: Mapping[uuid.UUID, bytes]) -> None: ...

    async def set_memory_vectors(self, model: str, vectors: Mapping[uuid.UUID, bytes]) -> None: ...


@dataclass(frozen=True)
class Neighbour:
    id: uuid.UUID
    #: Cosine similarity, 1 is identical.
    similarity: float


@dataclass(frozen=True)
class DenseQuery:
    user_id: uuid.UUID
    model: str
    vector: bytes
    #: Only chunks of these documents.
    documents: Sequence[uuid.UUID]
    limit: int
