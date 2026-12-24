"""ProjectStore on PostgreSQL (C2)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Final

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import metadata
from app.services.projects.store import LibraryRow, ProjectRecord

_PROJECTS: Final = metadata.tables["projects"]
_CONVERSATIONS: Final = metadata.tables["conversations"]
_DOCUMENTS: Final = metadata.tables["documents"]
_FILES: Final = metadata.tables["files"]
_LINKS: Final = metadata.tables["project_files"]
_CHUNKS: Final = metadata.tables["doc_chunks"]
_ROWS: Final = select(*(_PROJECTS.c[name] for name in ProjectRecord.__dataclass_fields__))


class SqlProjectStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def projects(self, user_id: uuid.UUID) -> list[ProjectRecord]:
        query = _ROWS.where(_PROJECTS.c.user_id == user_id).order_by(
            _PROJECTS.c.created_at.desc(), _PROJECTS.c.id.desc()
        )
        async with self._engine.connect() as conn:
            return [ProjectRecord(**row) for row in (await conn.execute(query)).mappings()]

    async def project(self, user_id: uuid.UUID, project_id: uuid.UUID) -> ProjectRecord | None:
        query = _ROWS.where(_PROJECTS.c.user_id == user_id, _PROJECTS.c.id == project_id)
        async with self._engine.connect() as conn:
            row = (await conn.execute(query)).mappings().first()
        return None if row is None else ProjectRecord(**row)

    async def insert_project(self, row: ProjectRecord) -> None:
        values = {name: getattr(row, name) for name in row.__dataclass_fields__}
        async with self._engine.begin() as conn:
            await conn.execute(insert(_PROJECTS).values(values))

    async def update_project(
        self, project_id: uuid.UUID, values: Mapping[str, object], floor: tuple[str, ...]
    ) -> None:
        change = update(_PROJECTS).where(_PROJECTS.c.id == project_id).values(dict(values))
        lift = (
            update(_CONVERSATIONS)
            .where(
                _CONVERSATIONS.c.project_id == project_id,
                _CONVERSATIONS.c.sensitivity.in_(floor),
            )
            .values(sensitivity=values.get("default_sensitivity"))
        )
        async with self._engine.begin() as conn:
            await conn.execute(change)
            if floor:
                await conn.execute(lift)

    async def delete_project(self, user_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        query = delete(_PROJECTS).where(
            _PROJECTS.c.id == project_id, _PROJECTS.c.user_id == user_id
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def link(self, project_id: uuid.UUID, document_id: uuid.UUID) -> None:
        values = {"project_id": project_id, "document_id": document_id}
        async with self._engine.begin() as conn:
            await conn.execute(insert(_LINKS).values(values))

    async def library(
        self, user_id: uuid.UUID, document_id: uuid.UUID | None = None
    ) -> list[LibraryRow]:
        own = _CHUNKS.c.document_id == _DOCUMENTS.c.id
        chunks = select(func.count()).select_from(_CHUNKS).where(own)
        project = (
            select(_LINKS.c.project_id).where(_LINKS.c.document_id == _DOCUMENTS.c.id).limit(1)
        )
        query = (
            select(
                _DOCUMENTS.c.id,
                _DOCUMENTS.c.file_id,
                _DOCUMENTS.c.title_enc,
                _DOCUMENTS.c.status,
                _FILES.c.mime,
                _FILES.c.size,
                _FILES.c.scan_status,
                _FILES.c.parse_status,
                _FILES.c.created_at,
                _FILES.c.ocr_text_enc.label("report_enc"),
                project.scalar_subquery().label("project_id"),
                chunks.scalar_subquery().label("chunks"),
                chunks.where(_CHUNKS.c.embedding.is_not(None)).scalar_subquery().label("embedded"),
            )
            .join(_FILES, _FILES.c.id == _DOCUMENTS.c.file_id)
            .where(_DOCUMENTS.c.user_id == user_id, _FILES.c.conversation_id.is_(None))
            .order_by(_FILES.c.created_at.desc(), _DOCUMENTS.c.id.desc())
        )
        if document_id is not None:
            query = query.where(_DOCUMENTS.c.id == document_id)
        async with self._engine.connect() as conn:
            return [LibraryRow(**row) for row in (await conn.execute(query)).mappings()]
