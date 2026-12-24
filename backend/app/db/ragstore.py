"""Rows behind the lexical index, the retrieval and the memory (C2, C9)."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Final

from sqlalchemy import (
    LargeBinary,
    delete,
    func,
    insert,
    select,
    type_coerce,
    update,
)

from app.db.models import metadata
from app.db.vectorstore import SqlVectorStore
from app.services.chat.states import TERMINAL
from app.services.rag.store import (
    ChunkRow,
    ConversationTexts,
    Group,
    GroupKind,
    MemoryRecord,
    SealedText,
)

_CONVERSATIONS: Final = metadata.tables["conversations"]
_MESSAGES: Final = metadata.tables["messages"]
_DOCUMENTS: Final = metadata.tables["documents"]
_CHUNKS: Final = metadata.tables["doc_chunks"]
_FILES: Final = metadata.tables["files"]
_MEMORY: Final = metadata.tables["memory_items"]
_LINKS: Final = metadata.tables["project_files"]
_READY: Final = "READY"
_FINISHED: Final = _MESSAGES.c.status.in_([status.value for status in TERMINAL])

_CHUNK_ROWS: Final = (
    select(
        _CHUNKS.c.id,
        _CHUNKS.c.document_id,
        _CHUNKS.c.idx,
        _CHUNKS.c.text_enc,
        _CHUNKS.c.meta,
        _DOCUMENTS.c.title_enc,
        _FILES.c.conversation_id,
    )
    .join(_DOCUMENTS, _DOCUMENTS.c.id == _CHUNKS.c.document_id)
    .join(_FILES, _FILES.c.id == _DOCUMENTS.c.file_id)
)


class SqlRagStore(SqlVectorStore):
    # -- lexical index ---------------------------------------------------------

    async def groups(self) -> list[Group]:
        title = func.encode(
            func.sha256(type_coerce(_CONVERSATIONS.c.title_enc, LargeBinary)), "hex"
        )
        finished = (
            select(func.count())
            .select_from(_MESSAGES)
            .where(_MESSAGES.c.conversation_id == _CONVERSATIONS.c.id, _FINISHED)
            .scalar_subquery()
        )
        conversations = select(
            _CONVERSATIONS.c.id,
            _CONVERSATIONS.c.user_id,
            func.concat(finished, ":", title),
        ).where(_CONVERSATIONS.c.deleted_at.is_(None))
        documents = (
            select(_DOCUMENTS.c.id, _DOCUMENTS.c.user_id, _FILES.c.conversation_id)
            .join(_FILES, _FILES.c.id == _DOCUMENTS.c.file_id)
            .where(_DOCUMENTS.c.status == _READY)
        )
        memory = select(_MEMORY.c.id, _MEMORY.c.user_id).where(_MEMORY.c.enabled.is_(True))
        found: list[Group] = []
        async with self._engine.connect() as conn:
            for key, user_id, revision in await conn.execute(conversations):
                found.append(Group(key, user_id, GroupKind.CONVERSATION, revision))
            for key, user_id, scope in await conn.execute(documents):
                found.append(Group(key, user_id, GroupKind.DOCUMENT, _READY, scope))
            for key, user_id in await conn.execute(memory):
                found.append(Group(key, user_id, GroupKind.MEMORY, _READY))
        return found

    async def conversation_texts(self, conversation_id: uuid.UUID) -> ConversationTexts:
        title = select(_CONVERSATIONS.c.title_enc).where(_CONVERSATIONS.c.id == conversation_id)
        messages = (
            select(_MESSAGES.c.id, _MESSAGES.c.content_enc)
            .where(_MESSAGES.c.conversation_id == conversation_id, _FINISHED)
            .order_by(_MESSAGES.c.created_at, _MESSAGES.c.id)
        )
        async with self._engine.connect() as conn:
            found = (await conn.execute(title)).scalar_one_or_none()
            rows = [(key, value) for key, value in (await conn.execute(messages))]
        return ConversationTexts(found, rows)

    async def document_texts(
        self, document_id: uuid.UUID, first: int, limit: int
    ) -> list[SealedText]:
        query = (
            select(_CHUNKS.c.id, _CHUNKS.c.text_enc)
            .where(_CHUNKS.c.document_id == document_id, _CHUNKS.c.idx >= first)
            .order_by(_CHUNKS.c.idx)
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return [SealedText(*row) for row in await conn.execute(query)]

    async def memory_texts(self, ids: Collection[uuid.UUID]) -> list[SealedText]:
        query = select(_MEMORY.c.id, _MEMORY.c.content_enc).where(
            _MEMORY.c.id.in_(ids), _MEMORY.c.enabled.is_(True)
        )
        async with self._engine.connect() as conn:
            return [SealedText(*row) for row in await conn.execute(query)]

    # -- retrieval -------------------------------------------------------------

    async def scope(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None, conversation_id: uuid.UUID
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        linked = select(_LINKS.c.document_id).where(_LINKS.c.document_id == _DOCUMENTS.c.id)
        if project_id is None:
            shared = ~linked.exists()
        else:
            shared = linked.where(_LINKS.c.project_id == project_id).exists()
        query = (
            select(_DOCUMENTS.c.id, _FILES.c.conversation_id)
            .join(_FILES, _FILES.c.id == _DOCUMENTS.c.file_id)
            .where(
                _DOCUMENTS.c.user_id == user_id,
                _DOCUMENTS.c.status == _READY,
                (_FILES.c.conversation_id == conversation_id)
                | (_FILES.c.conversation_id.is_(None) & shared),
            )
        )
        async with self._engine.connect() as conn:
            return {row[0]: row[1] for row in await conn.execute(query)}

    async def has_memory(self, user_id: uuid.UUID) -> bool:
        query = select(_MEMORY.c.id).where(
            _MEMORY.c.user_id == user_id, _MEMORY.c.enabled.is_(True)
        )
        async with self._engine.connect() as conn:
            return (await conn.execute(query.limit(1))).first() is not None

    async def chunk_rows(self, ids: Collection[uuid.UUID]) -> list[ChunkRow]:
        async with self._engine.connect() as conn:
            query = _CHUNK_ROWS.where(_CHUNKS.c.id.in_(ids))
            return [ChunkRow(*row) for row in await conn.execute(query)]

    async def repository_maps(self, project_id: uuid.UUID) -> list[ChunkRow]:
        query = (
            _CHUNK_ROWS.join(_LINKS, _LINKS.c.document_id == _DOCUMENTS.c.id)
            .where(
                _LINKS.c.project_id == project_id,
                _DOCUMENTS.c.status == _READY,
                _CHUNKS.c.idx == 0,
                _CHUNKS.c.meta.has_key("map"),
            )
            .order_by(_DOCUMENTS.c.id)
        )
        async with self._engine.connect() as conn:
            return [ChunkRow(*row) for row in await conn.execute(query)]

    # -- memory ----------------------------------------------------------------

    async def memory_items(self, user_id: uuid.UUID) -> list[MemoryRecord]:
        query = (
            select(*(_MEMORY.c[name] for name in MemoryRecord.__dataclass_fields__))
            .where(_MEMORY.c.user_id == user_id)
            .order_by(_MEMORY.c.created_at.desc(), _MEMORY.c.id.desc())
        )
        async with self._engine.connect() as conn:
            return [MemoryRecord(**row) for row in (await conn.execute(query)).mappings()]

    async def insert_memory(self, row: MemoryRecord) -> None:
        values = {name: getattr(row, name) for name in row.__dataclass_fields__}
        async with self._engine.begin() as conn:
            await conn.execute(insert(_MEMORY).values(values))

    async def enable_memory(self, user_id: uuid.UUID, item_id: uuid.UUID, enabled: bool) -> bool:
        query = (
            update(_MEMORY)
            .where(_MEMORY.c.id == item_id, _MEMORY.c.user_id == user_id)
            .values(enabled=enabled)
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def delete_memory(self, user_id: uuid.UUID, item_id: uuid.UUID) -> bool:
        query = delete(_MEMORY).where(_MEMORY.c.id == item_id, _MEMORY.c.user_id == user_id)
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1
