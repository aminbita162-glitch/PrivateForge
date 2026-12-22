"""SSE response of a message stream (C5, D4)."""

from __future__ import annotations

from contextlib import aclosing
from typing import Final

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.services.chat.events import EventSource

_HEADERS: Final = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}


class EventStream(StreamingResponse):
    """Closes the source when the response ends, also when the client disconnects."""

    media_type = "text/event-stream"

    def __init__(self, source: EventSource) -> None:
        self._source = source
        self._frames = source.frames()
        super().__init__(self._frames, headers=_HEADERS)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with aclosing(self._frames):
                await super().__call__(scope, receive, send)
        finally:
            self._source.close()
