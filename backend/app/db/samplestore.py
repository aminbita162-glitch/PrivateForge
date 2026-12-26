"""Random rows for the check after a restore (Phase 16 D3)."""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import metadata
from app.services.files.store import SCAN_CLEAN, FileRecord

_CONVERSATIONS: Final = metadata.tables["conversations"]
_FILES: Final = metadata.tables["files"]


class SqlSampleStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def conversations(self, limit: int) -> list[tuple[uuid.UUID, uuid.UUID]]:
        query = (
            select(_CONVERSATIONS.c.user_id, _CONVERSATIONS.c.id)
            .where(_CONVERSATIONS.c.deleted_at.is_(None))
            .order_by(func.random())
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return [(row[0], row[1]) for row in (await conn.execute(query)).all()]

    async def files(self, limit: int) -> list[FileRecord]:
        query = (
            select(*(_FILES.c[name] for name in FileRecord.__dataclass_fields__))
            .where(_FILES.c.scan_status == SCAN_CLEAN)
            .order_by(func.random())
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return [FileRecord(**row) for row in (await conn.execute(query)).mappings()]
