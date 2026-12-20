"""Explicit transaction helper (Phase 4 D2): no nested implicit commits.

Every unit of work goes through this context manager, which refuses to open a
transaction on a session that already has one, so implicit autobegin + nested
commit paths cannot appear in application code.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Protocol


class TransactionalSession(Protocol):
    """The part of AsyncSession the transaction helper relies on."""

    def in_transaction(self) -> bool: ...

    def begin(self) -> AbstractAsyncContextManager[object]: ...


class NestedTransactionError(RuntimeError):
    """Raised when a transaction is requested while one is already active."""


@asynccontextmanager
async def transaction(session: TransactionalSession) -> AsyncIterator[object]:
    """Run a unit of work in one transaction; commit on success, roll back on error."""
    if session.in_transaction():
        msg = "transaction() called on a session that is already in a transaction"
        raise NestedTransactionError(msg)
    async with session.begin():
        yield session
