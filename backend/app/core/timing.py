"""Injectable waiting (ADD-21): timeouts are built on `Sleep`, so tests drive them by hand."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

#: asyncio.sleep in the application, a manual clock in tests.
Sleep = Callable[[float], Awaitable[None]]


async def within(seconds: float, event: asyncio.Event, sleep: Sleep) -> bool:
    """Wait for `event` for at most `seconds`; True when it was set in time."""
    if event.is_set():
        return True
    waiter = asyncio.ensure_future(event.wait())
    timer = asyncio.ensure_future(sleep(seconds))
    try:
        await asyncio.wait({waiter, timer}, return_when=asyncio.FIRST_COMPLETED)
        return event.is_set()
    finally:
        waiter.cancel()
        timer.cancel()
