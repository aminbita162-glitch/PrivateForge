"""Manual time for asyncio code: sleepers wake only through advance() (R-053)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

from app.core.clock import FrozenClock


class ManualTime(FrozenClock):
    """Clock and sleep in one object."""

    def __init__(self) -> None:
        super().__init__(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), monotonic_start=100.0)
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []
        self.slept: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        wake: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.monotonic() + seconds, wake))
        await wake

    async def pass_time(self, seconds: float, step: float = 0.25) -> None:
        """Advance in small steps and let every woken task run.

        Tasks that were just created register their first sleep before time moves.
        """
        await settle()
        remaining = seconds
        while remaining > 0:
            self.advance(min(step, remaining))
            remaining -= step
            due = [item for item in self._sleepers if item[0] <= self.monotonic()]
            self._sleepers = [item for item in self._sleepers if item[0] > self.monotonic()]
            for _, wake in due:
                if not wake.done():
                    wake.set_result(None)
            await settle()


async def settle(rounds: int = 50) -> None:
    """Run the event loop until ready callbacks are exhausted (no time passes)."""
    for _ in range(rounds):
        await asyncio.sleep(0)


async def until(condition: Callable[[], bool], limit_s: float = 10.0) -> None:
    """Wait for a condition that other tasks will make true.

    Synchronous dependencies run in worker threads. The number of loop turns they take
    depends on the load of the machine, so the limit is real time, and the short sleep
    leaves the processor to those threads.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_s
    while not condition():
        if loop.time() > deadline:
            msg = "condition not reached"
            raise AssertionError(msg)
        await asyncio.sleep(0.001)
