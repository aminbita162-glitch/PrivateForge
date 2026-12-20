"""ASGI middleware: request id in/out and metadata-only request logging.

Pure ASGI (no BaseHTTPMiddleware) so streaming responses are never buffered.
Security placeholder: nothing here reads or logs bodies, headers with credentials,
cookies, raw paths or query strings; only the matched route template is logged.
"""

from __future__ import annotations

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.clock import Clock
from app.core.request_id import HEADER, new_request_id, parse_request_id

log = structlog.get_logger("app.http")

_HEADER_BYTES = HEADER.encode("latin-1")


def _incoming_request_id(scope: Scope) -> str | None:
    values = [v for k, v in scope.get("headers", []) if k.lower() == _HEADER_BYTES]
    if len(values) != 1:
        return None
    try:
        raw = values[0].decode("ascii")
    except UnicodeDecodeError:
        return None
    return parse_request_id(raw)


def _route_template(scope: Scope) -> str:
    path = getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) else "<unmatched>"


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, clock: Clock) -> None:
        self._app = app
        self._clock = clock

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or new_request_id()
        scope.setdefault("state", {})["request_id"] = request_id
        status = {"code": 500}
        started = self._clock.monotonic()

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = int(message["status"])
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_request_id)
        finally:
            log.info(
                "request.completed",
                method=scope.get("method"),
                route=_route_template(scope),
                status=status["code"],
                duration_ms=round((self._clock.monotonic() - started) * 1000, 3),
                request_id=request_id,
            )
