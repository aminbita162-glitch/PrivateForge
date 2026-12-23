"""PseudonymStore on pseudonym_map (C2, C7)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Final

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import metadata
from app.services.privacy.pseudonyms import PseudonymRow

_MAP: Final = metadata.tables["pseudonym_map"]
_UNIQUE_VIOLATION: Final = "23505"


class SqlPseudonymStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def pseudonyms(self, conversation_id: uuid.UUID) -> list[PseudonymRow]:
        query = select(_MAP.c.placeholder, _MAP.c.kind, _MAP.c.original_enc).where(
            _MAP.c.conversation_id == conversation_id
        )
        async with self._engine.connect() as conn:
            return [PseudonymRow(row[0], row[1], row[2]) for row in await conn.execute(query)]

    async def add_pseudonyms(
        self, conversation_id: uuid.UUID, rows: Sequence[PseudonymRow]
    ) -> bool:
        values = [
            {
                "conversation_id": conversation_id,
                "placeholder": row.placeholder,
                "kind": row.kind,
                "original_enc": row.original_enc,
            }
            for row in rows
        ]
        try:
            async with self._engine.begin() as conn:
                await conn.execute(insert(_MAP), values)
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
                raise
            return False
        return True
