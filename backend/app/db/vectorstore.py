"""Vectors in PostgreSQL (C2, C9): pgvector columns of doc_chunks and memory_items."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Final

from sqlalchemy import ColumnElement, Table, Text, bindparam, cast, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import metadata
from app.db.pgtypes import VECTOR
from app.services.rag.embedding import DIMENSION, literal
from app.services.rag.store import DenseQuery, Neighbour, SealedText

_CHUNKS: Final = metadata.tables["doc_chunks"]
_DOCUMENTS: Final = metadata.tables["documents"]
_FILES: Final = metadata.tables["files"]
_MEMORY: Final = metadata.tables["memory_items"]
#: Filters apply after the index; without this a filtered search could return too few rows.
_ITERATIVE: Final = text("SET LOCAL hnsw.iterative_scan = strict_order")
_READY: Final = "READY"


def _stale(table: Table, model: str) -> ColumnElement[bool]:
    return or_(table.c.embedding.is_(None), table.c.embedding_model.is_distinct_from(model))


def _vector(raw: bytes) -> ColumnElement[bytes]:
    return cast(literal(raw), VECTOR(DIMENSION))


class SqlVectorStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    # -- worker ----------------------------------------------------------------

    async def stale_documents(self, model: str, limit: int) -> list[uuid.UUID]:
        stale = _stale(_CHUNKS, model) & (_CHUNKS.c.document_id == _DOCUMENTS.c.id)
        query = (
            select(_DOCUMENTS.c.id)
            .where(_DOCUMENTS.c.status == _READY, select(_CHUNKS.c.id).where(stale).exists())
            .order_by(_DOCUMENTS.c.id)
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return list((await conn.execute(query)).scalars())

    async def stale_chunks(
        self, document_id: uuid.UUID, model: str, limit: int
    ) -> list[SealedText]:
        query = (
            select(_CHUNKS.c.id, _CHUNKS.c.text_enc, _FILES.c.conversation_id)
            .join(_DOCUMENTS, _DOCUMENTS.c.id == _CHUNKS.c.document_id)
            .join(_FILES, _FILES.c.id == _DOCUMENTS.c.file_id)
            .where(_CHUNKS.c.document_id == document_id, _stale(_CHUNKS, model))
            .order_by(_CHUNKS.c.idx)
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return [SealedText(*row) for row in (await conn.execute(query)).tuples()]

    async def stale_memory(self, model: str, limit: int) -> list[SealedText]:
        query = (
            select(_MEMORY.c.id, _MEMORY.c.content_enc)
            .where(_stale(_MEMORY, model))
            .order_by(_MEMORY.c.id)
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return [SealedText(*row) for row in (await conn.execute(query)).tuples()]

    async def set_chunk_vectors(self, model: str, vectors: Mapping[uuid.UUID, bytes]) -> None:
        await self._set(_CHUNKS, model, vectors)

    async def set_memory_vectors(self, model: str, vectors: Mapping[uuid.UUID, bytes]) -> None:
        await self._set(_MEMORY, model, vectors)

    async def _set(self, table: Table, model: str, vectors: Mapping[uuid.UUID, bytes]) -> None:
        if not vectors:
            return
        query = (
            update(table)
            .where(table.c.id == bindparam("row"))
            .values(
                embedding=cast(bindparam("vector", type_=Text), VECTOR(DIMENSION)),
                embedding_model=model,
            )
        )
        rows = [{"row": key, "vector": literal(raw)} for key, raw in vectors.items()]
        async with self._engine.begin() as conn:
            await conn.execute(query, rows)

    # -- backend ---------------------------------------------------------------

    async def near_chunks(self, query: DenseQuery) -> list[Neighbour]:
        if not query.documents:
            return []
        distance = _CHUNKS.c.embedding.op("<=>")(_vector(query.vector))
        statement = (
            select(_CHUNKS.c.id, distance)
            .join(_DOCUMENTS, _DOCUMENTS.c.id == _CHUNKS.c.document_id)
            .where(
                _DOCUMENTS.c.user_id == query.user_id,
                _CHUNKS.c.document_id.in_(query.documents),
                _CHUNKS.c.embedding_model == query.model,
            )
            .order_by(distance)
            .limit(query.limit)
        )
        async with self._engine.begin() as conn:
            await conn.execute(_ITERATIVE)
            rows = (await conn.execute(statement)).tuples().all()
        return [Neighbour(key, 1 - float(far)) for key, far in rows]

    async def near_memory(self, query: DenseQuery) -> list[Neighbour]:
        distance = _MEMORY.c.embedding.op("<=>")(_vector(query.vector))
        statement = (
            select(_MEMORY.c.id, distance)
            .where(
                _MEMORY.c.user_id == query.user_id,
                _MEMORY.c.enabled.is_(True),
                _MEMORY.c.embedding_model == query.model,
            )
            .order_by(distance)
            .limit(query.limit)
        )
        async with self._engine.begin() as conn:
            await conn.execute(_ITERATIVE)
            rows = (await conn.execute(statement)).tuples().all()
        return [Neighbour(key, 1 - float(far)) for key, far in rows]
