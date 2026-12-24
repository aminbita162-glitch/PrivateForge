"""In-memory twins of the RAG stores (unit tests; the SQL is covered in tests/chat)."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace

from app.core.crypto.columns import ColumnRef, EncryptedText
from app.core.crypto.registry import KeyService
from app.services.chat.states import TERMINAL
from app.services.rag.embedding import EmbeddingModel, unpack
from app.services.rag.store import (
    ChunkRow,
    ConversationTexts,
    DenseQuery,
    Group,
    GroupKind,
    MemoryRecord,
    Neighbour,
    SealedText,
)
from app.workers.encoder import Encoder, FakeEncoder
from tests.chat.fakes import MemoryChatStore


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

    def __init__(self, encoder: Encoder | None = None) -> None:
        self.encoder = encoder or FakeEncoder()
        self.model: EmbeddingModel = self.encoder.model
        self.available = True

    async def vector(self, text: str) -> bytes | None:
        return self.encoder.encode([text], question=True)[0] if self.available else None


@dataclass(frozen=True)
class StoredDocument:
    id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None


class MemoryRagStore:
    """SearchStore and MemoryStore protocols over the in-memory chat store."""

    def __init__(self, chat: MemoryChatStore | None = None, encoder: Encoder | None = None) -> None:
        self.chat = chat or MemoryChatStore()
        self.encoder = encoder or FakeEncoder()
        self.documents: dict[uuid.UUID, StoredDocument] = {}
        self.chunks: dict[uuid.UUID, ChunkRow] = {}
        self.vectors: dict[uuid.UUID, bytes] = {}
        self.items: dict[uuid.UUID, MemoryRecord] = {}

    # -- what the worker would do ------------------------------------------------

    async def add_document(
        self, keys: KeyService, document: StoredDocument, title: str, texts: Collection[str]
    ) -> list[uuid.UUID]:
        dek_id = keys.active_global()
        if document.conversation_id is not None:
            dek_id = await keys.conversation_dek(document.conversation_id)
        ref = ColumnRef("documents", "title_enc", document.id, dek_id)
        title_enc = await EncryptedText.seal(keys, ref, title)
        found: list[uuid.UUID] = []
        for idx, text in enumerate(texts):
            chunk_id = uuid.uuid4()
            sealed = await EncryptedText.seal(
                keys, ColumnRef("doc_chunks", "text_enc", chunk_id, dek_id), text
            )
            meta = {"page": idx + 1}
            self.chunks[chunk_id] = ChunkRow(
                chunk_id, document.id, idx, sealed, meta, title_enc, document.conversation_id
            )
            self.vectors[chunk_id] = self.encoder.encode([text], question=False)[0]
            found.append(chunk_id)
        self.documents[document.id] = document
        return found

    def drop_document(self, document_id: uuid.UUID) -> None:
        del self.documents[document_id]
        for key in [key for key, row in self.chunks.items() if row.document_id == document_id]:
            del self.chunks[key]
            del self.vectors[key]

    # -- IndexSource -------------------------------------------------------------

    async def groups(self) -> list[Group]:
        found = []
        for row in self.chat.rows.values():
            if row.id in self.chat.deleted:
                continue
            done = [m for m in await self.chat.messages(row.id) if m.state in TERMINAL]
            title = "" if row.title_enc is None else row.title_enc.blob.hex()
            revision = f"{len(done)}:{title}"
            found.append(Group(row.id, row.user_id, GroupKind.CONVERSATION, revision))
        found += [
            Group(row.id, row.user_id, GroupKind.DOCUMENT, "READY", row.conversation_id)
            for row in self.documents.values()
        ]
        found += [
            Group(row.id, row.user_id, GroupKind.MEMORY, "READY")
            for row in self.items.values()
            if row.enabled
        ]
        return found

    async def conversation_texts(self, conversation_id: uuid.UUID) -> ConversationTexts:
        rows = await self.chat.messages(conversation_id)
        texts = [(row.id, row.content_enc) for row in rows if row.state in TERMINAL]
        return ConversationTexts(self.chat.rows[conversation_id].title_enc, texts)

    async def document_texts(
        self, document_id: uuid.UUID, first: int, limit: int
    ) -> list[SealedText]:
        rows = sorted(
            (row for row in self.chunks.values() if row.document_id == document_id),
            key=lambda row: row.idx,
        )
        return [SealedText(row.id, row.text_enc) for row in rows if row.idx >= first][:limit]

    async def memory_texts(self, ids: Collection[uuid.UUID]) -> list[SealedText]:
        return [
            SealedText(row.id, row.content_enc)
            for row in self.items.values()
            if row.id in ids and row.enabled
        ]

    # -- SearchStore -------------------------------------------------------------

    async def scope(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None, conversation_id: uuid.UUID
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        return {
            row.id: row.conversation_id
            for row in self.documents.values()
            if row.user_id == user_id
            and (
                row.conversation_id == conversation_id
                or (row.conversation_id is None and row.project_id == project_id)
            )
        }

    async def has_memory(self, user_id: uuid.UUID) -> bool:
        return any(row.user_id == user_id and row.enabled for row in self.items.values())

    async def repository_maps(self, project_id: uuid.UUID) -> list[ChunkRow]:
        inside = {row.id for row in self.documents.values() if row.project_id == project_id}
        rows = [row for row in self.chunks.values() if row.document_id in inside]
        return [row for row in rows if "map" in (row.meta or {})]

    async def chunk_rows(self, ids: Collection[uuid.UUID]) -> list[ChunkRow]:
        return [row for row in self.chunks.values() if row.id in ids]

    def _near(self, query: DenseQuery, ids: Collection[uuid.UUID]) -> list[Neighbour]:
        wanted = unpack(query.vector)
        found = [
            Neighbour(key, sum(a * b for a, b in zip(wanted, unpack(raw), strict=True)))
            for key, raw in self.vectors.items()
            if key in ids
        ]
        return sorted(found, key=lambda item: -item.similarity)[: query.limit]

    async def near_chunks(self, query: DenseQuery) -> list[Neighbour]:
        ids = [row.id for row in self.chunks.values() if row.document_id in query.documents]
        return self._near(query, ids)

    async def near_memory(self, query: DenseQuery) -> list[Neighbour]:
        return self._near(query, [row.id for row in self.items.values() if row.enabled])

    # -- MemoryStore -------------------------------------------------------------

    async def memory_items(self, user_id: uuid.UUID) -> list[MemoryRecord]:
        return [row for row in self.items.values() if row.user_id == user_id][::-1]

    async def insert_memory(self, row: MemoryRecord) -> None:
        self.items[row.id] = row

    async def enable_memory(self, user_id: uuid.UUID, item_id: uuid.UUID, enabled: bool) -> bool:
        row = self.items.get(item_id)
        if row is None or row.user_id != user_id:
            return False
        self.items[item_id] = replace(row, enabled=enabled)
        return True

    async def delete_memory(self, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        row = self.items.get(item_id)
        if row is None or row.user_id != user_id:
            return False
        del self.items[item_id]
        self.vectors.pop(item_id, None)
        return True
