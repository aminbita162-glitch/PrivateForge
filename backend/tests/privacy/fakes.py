"""In-memory twins of the privacy stores."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence

from app.services.privacy.pseudonyms import PseudonymRow


class MemoryPseudonymStore:
    """The protocol twin of app.db.pseudonymstore.SqlPseudonymStore."""

    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, str], PseudonymRow] = {}
        #: Rows another process stores just before the next insert.
        self.rivals: list[tuple[uuid.UUID, PseudonymRow]] = []
        self.always_busy = False

    async def pseudonyms(self, conversation_id: uuid.UUID) -> list[PseudonymRow]:
        await asyncio.sleep(0)
        return [row for (owner, _), row in self.rows.items() if owner == conversation_id]

    async def add_pseudonyms(
        self, conversation_id: uuid.UUID, rows: Sequence[PseudonymRow]
    ) -> bool:
        await asyncio.sleep(0)
        for owner, row in self.rivals:
            self.rows[owner, row.placeholder] = row
        self.rivals.clear()
        keys = [(conversation_id, row.placeholder) for row in rows]
        if self.always_busy or any(key in self.rows for key in keys):
            return False
        self.rows.update(zip(keys, rows, strict=True))
        return True
