"""Stored vectors and the rows they belong to (C9). SQL in app.db.vectorstore."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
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


class GroupKind(StrEnum):
    CONVERSATION = "conversation"
    DOCUMENT = "document"
    MEMORY = "memory"


@dataclass(frozen=True)
class Group:
    """What the lexical index holds together: a conversation, a document or a memory item."""

    id: uuid.UUID
    user_id: uuid.UUID
    kind: GroupKind
    #: Changes whenever the entries of the group have to be read again.
    revision: str
    conversation_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ConversationTexts:
    title_enc: Sealed | None
    messages: Sequence[tuple[uuid.UUID, Sealed]]


@dataclass(frozen=True)
class ChunkRow:
    """A chunk with what a citation needs."""

    id: uuid.UUID
    document_id: uuid.UUID
    idx: int
    text_enc: Sealed
    meta: Mapping[str, object] | None
    title_enc: Sealed | None
    conversation_id: uuid.UUID | None


@dataclass(frozen=True)
class MemoryRecord:
    id: uuid.UUID
    user_id: uuid.UUID
    content_enc: Sealed = field(repr=False)
    created_at: datetime
    source: str = "manual"
    enabled: bool = True


class IndexSource(Protocol):
    """What the lexical index is built from."""

    async def groups(self) -> list[Group]:
        """Every live conversation, finished document and enabled memory item."""
        ...

    async def conversation_texts(self, conversation_id: uuid.UUID) -> ConversationTexts:
        """Title and finished messages."""
        ...

    async def document_texts(
        self, document_id: uuid.UUID, first: int, limit: int
    ) -> list[SealedText]:
        """Chunks from number `first` on."""
        ...

    async def memory_texts(self, ids: Collection[uuid.UUID]) -> list[SealedText]:
        """These items as far as they are enabled."""
        ...


class SearchStore(IndexSource, Protocol):
    """Backend side of the retrieval."""

    async def scope(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None, conversation_id: uuid.UUID
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        """Finished documents a conversation may use, each with its key scope.

        Its own files, and the files of its project; without a project the files that belong
        to no project. The files of one project are never found from outside of it.
        """
        ...

    async def has_memory(self, user_id: uuid.UUID) -> bool: ...

    async def repository_maps(self, project_id: uuid.UUID) -> list[ChunkRow]:
        """The map of every imported repository of a project (Phase 13 D6)."""
        ...

    async def chunk_rows(self, ids: Collection[uuid.UUID]) -> list[ChunkRow]: ...

    async def near_chunks(self, query: DenseQuery) -> list[Neighbour]: ...

    async def near_memory(self, query: DenseQuery) -> list[Neighbour]: ...


class MemoryStore(Protocol):
    async def memory_items(self, user_id: uuid.UUID) -> list[MemoryRecord]:
        """Newest first."""
        ...

    async def insert_memory(self, row: MemoryRecord) -> None: ...

    async def enable_memory(self, user_id: uuid.UUID, item_id: uuid.UUID, enabled: bool) -> bool:
        """False when the user has no such item."""
        ...

    async def delete_memory(self, user_id: uuid.UUID, item_id: uuid.UUID) -> bool: ...
