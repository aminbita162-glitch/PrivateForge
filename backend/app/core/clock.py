"""Injectable clock (ADD-21): code never reads wall or monotonic time directly."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    """Source of time. now() is timezone-aware UTC; monotonic() is for durations."""

    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...


class SystemClock:
    """Real clock."""

    def now(self) -> datetime:
        return datetime.now(tz=UTC)

    def monotonic(self) -> float:
        return time.monotonic()


class FrozenClock:
    """Deterministic clock for tests; time moves only through advance()."""

    def __init__(self, start: datetime, monotonic_start: float = 0.0) -> None:
        if start.tzinfo is None or start.utcoffset() != timedelta(0):
            msg = "FrozenClock start must be timezone-aware UTC"
            raise ValueError(msg)
        self._now = start
        self._monotonic = monotonic_start

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            msg = "time cannot move backwards"
            raise ValueError(msg)
        self._now += timedelta(seconds=seconds)
        self._monotonic += seconds

    def drift(self, seconds: float) -> None:
        """Somebody sets the wall clock, in either direction; durations are not affected."""
        self._now += timedelta(seconds=seconds)
