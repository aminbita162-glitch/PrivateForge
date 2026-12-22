"""Injectable waiting (ADD-21): timeouts are built on `Sleep`, so tests drive them by hand."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

#: asyncio.sleep in the application, a manual clock in tests.
Sleep = Callable[[float], Awaitable[None]]
