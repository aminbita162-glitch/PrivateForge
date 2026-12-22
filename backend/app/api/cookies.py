"""Session and CSRF cookies (C4) and the response middleware that sends them.

Cookies are queued on the request state and added when the response starts, so they are
also sent with streaming, error and prebuilt responses. Responses below /api/v1/auth are
never cached (Phase 6 D4).
"""

from __future__ import annotations

from typing import Final

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.v1 import API_PREFIX
from app.services.auth.sessions import Principal
from app.services.auth.tokens import csrf_token

SESSION_COOKIE: Final = "__Host-sid"
CSRF_COOKIE: Final = "__Host-csrf"
AUTH_PREFIX: Final = f"{API_PREFIX}/auth"
_QUEUE: Final = "pf_set_cookies"
_ATTRIBUTES: Final = "Path=/; Secure; SameSite=Strict"


def _queue(request: Request, *values: str) -> None:
    """Replace whatever was queued earlier in this request."""
    request.scope.setdefault("state", {})[_QUEUE] = values


def send_session(request: Request, principal: Principal) -> None:
    """Queue the cookies of a new or rotated session token."""
    if principal.new_token is None:
        return
    csrf = csrf_token(principal.session.csrf_seed, principal.session.id)
    _queue(
        request,
        f"{SESSION_COOKIE}={principal.new_token}; HttpOnly; {_ATTRIBUTES}",
        f"{CSRF_COOKIE}={csrf}; {_ATTRIBUTES}",
    )


def clear_session(request: Request) -> None:
    """Queue the removal of both cookies."""
    _queue(
        request,
        f"{SESSION_COOKIE}=; Max-Age=0; HttpOnly; {_ATTRIBUTES}",
        f"{CSRF_COOKIE}=; Max-Age=0; {_ATTRIBUTES}",
    )


class AuthResponseMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        is_auth = str(scope["path"]).startswith(AUTH_PREFIX)

        async def send_with_cookies(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                cookies = scope.get("state", {}).get(_QUEUE, ())
                for value in cookies:
                    headers.append("Set-Cookie", value)
                if is_auth or cookies:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self._app(scope, receive, send_with_cookies)
