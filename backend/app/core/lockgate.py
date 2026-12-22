"""LOCKED state gate (Phase 5 D2): data routes answer 423 until the keys are unlocked.

Pure ASGI. Only the health endpoint is exempt (C3: only health and login page
assets work while locked; the SPA assets are served by Caddy, not by this
process). Every other /api/ path - including paths of routers added in later
phases - is refused before routing, so no data handler can run without keys.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.v1 import API_PREFIX
from app.core.errors import code_for_status, error_body, request_id_of

#: Paths that work while LOCKED.
LOCK_EXEMPT: Final = frozenset({f"{API_PREFIX}/health"})
LOCKED_STATUS: Final = 423


class LockGateMiddleware:
    def __init__(self, app: ASGIApp, is_unlocked: Callable[[], bool]) -> None:
        self._app = app
        self._is_unlocked = is_unlocked

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and str(scope.get("path", "")).startswith("/api/")
            and scope.get("path") not in LOCK_EXEMPT
            and not self._is_unlocked()
        ):
            request_id = request_id_of(Request(scope))
            body = error_body(code_for_status(LOCKED_STATUS), "Locked", request_id)
            await JSONResponse(body, status_code=LOCKED_STATUS)(scope, receive, send)
            return
        await self._app(scope, receive, send)
