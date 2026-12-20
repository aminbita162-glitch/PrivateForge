"""Repository layer skeletons (Phase 4 D2): plumbing only, no business logic.

Business methods arrive with the phases that need them; nothing here may
decide policy, encrypt or validate - repositories only move rows in and out
of sessions inside transactions opened by the caller (app.db.tx).
"""

from __future__ import annotations

import uuid
from typing import Generic, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Base

ModelT = TypeVar("ModelT", bound=Base)


class Repository(Generic[ModelT]):
    """Generic repository bound to one mapped class and one session."""

    model: type[ModelT]

    def __init__(self, session: AsyncSession, model: type[ModelT]) -> None:
        self._session = session
        self.model = model

    async def get(self, row_id: uuid.UUID) -> ModelT | None:
        """Return the row by primary key or None."""
        return await self._session.get(self.model, row_id)

    def add(self, instance: ModelT) -> None:
        """Stage a new row; the caller's transaction commits it."""
        self._session.add(instance)

    async def delete(self, instance: ModelT) -> None:
        """Stage a row deletion; the caller's transaction commits it."""
        await self._session.delete(instance)

    async def flush(self) -> None:
        """Send staged rows to the database without committing."""
        await self._session.flush()
