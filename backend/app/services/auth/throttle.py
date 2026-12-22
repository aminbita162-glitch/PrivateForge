"""Lockout after repeated failures, per account and per client address (C4).

Counters live in auth_throttle, so a restart does not reset them. Attempts on one account
run one after the other inside the single backend process (DEV-5): parallel guesses cannot
all pass the lock check before the first failure is counted.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Final

from app.services.auth.store import AuthTx

LOCK_AFTER: Final = 5
FIRST_LOCK_S: Final = 60
MAX_LOCK_S: Final = 3600


def lock_seconds(failures: int) -> int:
    """0 below five failures, then 1 min, doubling up to 1 h."""
    if failures < LOCK_AFTER:
        return 0
    doublings = min(failures - LOCK_AFTER, 16)
    return min(FIRST_LOCK_S << doublings, MAX_LOCK_S)


async def seconds_locked(tx: AuthTx, keys: Sequence[str], now: datetime) -> int:
    """Whole seconds until every key is free (0 = not locked)."""
    until = await tx.locked_until(keys)
    if until is None or until <= now:
        return 0
    return math.ceil((until - now).total_seconds())


async def record_failure(tx: AuthTx, keys: Sequence[str], now: datetime) -> list[str]:
    """Count a failure on every key; returns the keys that are locked by it."""
    locked: list[str] = []
    for key in keys:
        seconds = lock_seconds(await tx.add_failure(key, now))
        if seconds:
            await tx.set_lock(key, now + timedelta(seconds=seconds))
            locked.append(key)
    return locked


class KeyedLocks:
    """One asyncio lock per key, dropped when nobody uses it."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def hold(self, key: str) -> AsyncIterator[None]:
        lock, users = self._locks.get(key, (asyncio.Lock(), 0))
        self._locks[key] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._locks[key]
            if users == 1:
                del self._locks[key]
            else:
                self._locks[key] = (lock, users - 1)

    def __len__(self) -> int:
        return len(self._locks)
