from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.core.clock import FrozenClock, SystemClock


def test_system_clock_is_utc_aware() -> None:
    now = SystemClock().now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


def test_system_monotonic_does_not_go_backwards() -> None:
    clock = SystemClock()
    first = clock.monotonic()
    assert clock.monotonic() >= first


def test_frozen_clock_moves_only_on_advance() -> None:
    start = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    clock = FrozenClock(start, monotonic_start=5.0)
    assert clock.now() == start
    assert clock.monotonic() == 5.0
    clock.advance(1.5)
    assert clock.now() == start + timedelta(seconds=1.5)
    assert clock.monotonic() == 6.5


def test_frozen_clock_rejects_naive_or_non_utc_start() -> None:
    with pytest.raises(ValueError, match="UTC"):
        FrozenClock(datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="UTC"):
        FrozenClock(datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1))))


def test_frozen_clock_rejects_negative_advance() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(-1)
