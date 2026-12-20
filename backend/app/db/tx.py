"""Explicit transaction helper (Phase 4 D2): no nested implicit commits.

Every unit of work goes through this context manager, which refuses to open a
transaction on a session that already has one, so implicit autobegin + nested
commit paths cannot appear in application code.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession


class NestedTransactionError(RuntimeError):
    """Raised when a transaction is requested while one is already active."""


@asynccontextmanager
async def transaction(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """Run a unit of work in one transaction; commit on success, roll back on error."""
    if session.in_transaction():
        msg = "transaction() called on a session that is already in a transaction"
        raise NestedTransactionError(msg)
    async with session.begin():
        yield session
