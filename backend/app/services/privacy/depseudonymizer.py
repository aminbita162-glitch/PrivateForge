"""Restore placeholders in streamed text (C7.2): a pure state machine and its async adapter.

Nothing here logs: restored text holds original values.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncGenerator, Callable
from typing import Final

from app.core.timing import Sleep
from app.services.providers.base import DomainEvent, TextDelta

HOLD_LIMIT: Final = 32
HOLD_SECONDS: Final = 0.3
_PLACEHOLDER: Final = re.compile(r"<[A-Z]+_[0-9]+>")
_PREFIX: Final = re.compile(r"<[A-Z]*(?:_[0-9]*)?")

type Lookup = Callable[[str], str | None]


class Depseudonymizer:
    """PASS forwards text; HOLD keeps a possible placeholder until it is decided.

    The caller flushes after ``HOLD_SECONDS`` without a new delta and at the end of the
    stream, whatever the reason for the end. Restored values are never scanned again.
    """

    def __init__(self, lookup: Lookup) -> None:
        self._lookup = lookup
        self._held = ""

    @property
    def holding(self) -> bool:
        """Whether text is waiting for the next delta."""
        return bool(self._held)

    def feed(self, delta: str) -> str:
        """Return the text that is decided after this delta."""
        parts: list[str] = []
        for char in delta:
            if not self._held:
                if char == "<":
                    self._held = char
                else:
                    parts.append(char)
                continue
            if char == "<":
                # The held text cannot become a placeholder, but a new one may start here.
                parts.append(self._held)
                self._held = char
                continue
            self._held += char
            if _PLACEHOLDER.fullmatch(self._held):
                original = self._lookup(self._held)
                parts.append(self._held if original is None else original)
                self._held = ""
            elif len(self._held) >= HOLD_LIMIT or not _PREFIX.fullmatch(self._held):
                parts.append(self.flush())
        return "".join(parts)

    def flush(self) -> str:
        """Return the held text unchanged and go back to PASS."""
        held, self._held = self._held, ""
        return held


def restore(text: str, lookup: Lookup) -> str:
    """Return a complete text with every known placeholder restored."""
    machine = Depseudonymizer(lookup)
    return machine.feed(text) + machine.flush()


async def restored(
    events: AsyncGenerator[DomainEvent], machine: Depseudonymizer, sleep: Sleep
) -> AsyncGenerator[DomainEvent]:
    """Provider events with restored text.

    Held text is released after HOLD_SECONDS without a delta and before every other event.
    On cancellation the caller flushes the machine; `events` is closed by its owner.
    """

    async def following() -> DomainEvent | None:
        return await anext(events, None)

    # A task is needed only while text is held; every other delta is awaited directly.
    pending: asyncio.Task[DomainEvent | None] | None = None
    try:
        while True:
            if machine.holding:
                pending = pending or asyncio.create_task(following())
                timer = asyncio.ensure_future(sleep(HOLD_SECONDS))
                try:
                    await asyncio.wait({pending, timer}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    timer.cancel()
                if not pending.done():
                    yield TextDelta(machine.flush())
                    continue
            event = await (following() if pending is None else pending)
            pending = None
            text = machine.feed(event.text) if isinstance(event, TextDelta) else machine.flush()
            if text:
                yield TextDelta(text)
            if event is None:
                return
            if not isinstance(event, TextDelta):
                yield event
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.wait({pending})
