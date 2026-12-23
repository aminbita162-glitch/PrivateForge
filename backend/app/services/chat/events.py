"""SSE events of a message (C5): ids, framing and the events that end a stream.

Every event has id = seq, starting at 1 (message.start), then one per text delta. The live
stream and a later replay build start and end with the same functions, so ids never differ.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass
from typing import Final, Protocol

from app.services.chat.states import Status
from app.services.providers.base import is_retriable

PING: Final = b": ping\n\n"
START_SEQ: Final = 1
#: privacy.report directly follows message.start when something was replaced.
REPORT_SEQ: Final = 2


@dataclass(frozen=True)
class SseEvent:
    seq: int
    name: str
    data: Mapping[str, object]

    def frame(self) -> bytes:
        data = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
        return f"id: {self.seq}\nevent: {self.name}\ndata: {data}\n\n".encode()


@dataclass(frozen=True)
class Outcome:
    """How a stream ended."""

    status: Status
    error_code: str | None = None
    tokens: tuple[int, int] | None = None


def start_event(message_id: uuid.UUID, *, awaiting: bool = False) -> SseEvent:
    """`awaiting`: approval.required follows, and the answer starts after the decision."""
    status = Status.AWAITING_APPROVAL if awaiting else Status.STREAMING
    data = {"id": str(message_id), "status": status.value}
    return SseEvent(START_SEQ, "message.start", data)


def report_event(seq: int, data: Mapping[str, object]) -> SseEvent:
    """What the gateway replaced: {counts, secrets_masked}."""
    return SseEvent(seq, "privacy.report", data)


def approval_event(seq: int, data: Mapping[str, object]) -> SseEvent:
    """An image that needs a decision: {approval_id, preview_url}."""
    return SseEvent(seq, "approval.required", data)


def stored_event(seq: int, data: Mapping[str, object]) -> SseEvent:
    """An event that was stored as an object: an approval or the privacy report."""
    return approval_event(seq, data) if "approval_id" in data else report_event(seq, data)


def token_event(seq: int, text: str) -> SseEvent:
    return SseEvent(seq, "token", {"delta": text})


def closing_events(last_seq: int, outcome: Outcome) -> list[SseEvent]:
    """usage (when known), error (when there is one), message.end."""
    parts: list[tuple[str, Mapping[str, object]]] = []
    if outcome.tokens is not None:
        parts.append(("usage", {"in": outcome.tokens[0], "out": outcome.tokens[1]}))
    if outcome.error_code is not None:
        code = outcome.error_code
        parts.append(("error", {"code": code, "retriable": is_retriable(code)}))
    parts.append(("message.end", {"status": outcome.status.value}))
    return [SseEvent(last_seq + n, name, data) for n, (name, data) in enumerate(parts, start=1)]


class EventSource(Protocol):
    """Body of an SSE response; close() is called when the response ends for any reason."""

    def frames(self) -> AsyncGenerator[bytes]: ...

    def close(self) -> None: ...


class Replay:
    """The stored events of a finished message."""

    def __init__(self, events: list[SseEvent]) -> None:
        self._events = events

    async def frames(self) -> AsyncGenerator[bytes]:
        for event in self._events:
            yield event.frame()

    def close(self) -> None:
        """Nothing to stop."""
