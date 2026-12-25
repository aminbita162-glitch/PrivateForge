"""FastAPI dependencies of the auth layer (Phase 6 D1).

Every route outside PUBLIC_ROUTES depends on require_session (or on session_for_setup, for
the few routes a user needs to finish the first login), and every route that changes state
depends on require_csrf or, before a session exists, on require_same_origin. A test walks
the route table and enforces this.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Final

from fastapi import Depends, Request

from app.api.cookies import SESSION_COOKIE, send_session
from app.api.v1 import API_PREFIX
from app.core.client import client_ip
from app.core.crypto.compare import secure_compare
from app.core.errors import ApiError
from app.core.ratelimit import RateLimiter
from app.services.auth.service import AuthService, ReauthScope
from app.services.auth.sessions import Principal
from app.services.auth.tokens import ClientInfo, csrf_token

CSRF_HEADER: Final = "X-CSRF-Token"
#: Routes that work without a session.
PUBLIC_ROUTES: Final = frozenset(
    {
        f"{API_PREFIX}/health",
        f"{API_PREFIX}/auth/login",
        f"{API_PREFIX}/auth/login/totp",
        f"{API_PREFIX}/auth/recovery/use",
    }
)

#: Not routed by the proxy, and refused when a proxy header is present (app.api.metrics).
INTERNAL_ROUTES: Final = frozenset({"/metrics"})


def require_unlocked(request: Request) -> None:
    """423 while the keys are locked (the lock gate middleware refuses earlier)."""
    if not request.app.state.key_manager.is_unlocked():
        raise ApiError(423, "LOCKED")


def auth_service(
    request: Request, _unlocked: Annotated[None, Depends(require_unlocked)]
) -> AuthService:
    """The process auth service; 503 when the database or the pepper is missing."""
    service = request.app.state.auth
    if not isinstance(service, AuthService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Auth = Annotated[AuthService, Depends(auth_service)]


def client_info(request: Request, auth: Auth) -> ClientInfo:
    return auth.fingerprints.client(client_ip(request), request.headers.get("user-agent", ""))


Client = Annotated[ClientInfo, Depends(client_info)]


def require_same_origin(request: Request) -> None:
    """Origin must be this site; Sec-Fetch-Site, when sent, must be same-origin (C4)."""
    origins = request.headers.getlist("origin")
    host = request.headers.get("host", "")
    if len(origins) != 1 or not host or origins[0].lower() != f"https://{host.lower()}":
        raise ApiError(403, "ORIGIN_REJECTED")
    if any(value != "same-origin" for value in request.headers.getlist("sec-fetch-site")):
        raise ApiError(403, "ORIGIN_REJECTED")


async def session_for_setup(request: Request, auth: Auth, client: Client) -> Principal:
    """A valid session, including one that still has to finish the first-login setup."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED")
    principal = await auth.sessions.resolve(token, client)
    if principal is None:
        # The cookie is left alone: a late request with a replaced token must not make
        # the browser drop the current one.
        raise ApiError(401, "UNAUTHENTICATED")
    send_session(request, principal)
    limiter: RateLimiter = request.app.state.rate_limiter
    seconds = limiter.check("user", request.method, request.url.path, str(principal.user.id))
    if seconds:
        raise ApiError(429, "RATE_LIMITED", headers={"Retry-After": str(seconds)})
    return principal


SetupPrincipal = Annotated[Principal, Depends(session_for_setup)]


async def require_session(principal: SetupPrincipal) -> Principal:
    """A valid session of a user whose password and TOTP setup is complete."""
    if principal.user.setup_pending:
        raise ApiError(403, "SETUP_REQUIRED")
    return principal


CurrentPrincipal = Annotated[Principal, Depends(require_session)]


async def require_csrf(
    request: Request,
    _origin: Annotated[None, Depends(require_same_origin)],
    principal: SetupPrincipal,
) -> None:
    """X-CSRF-Token must equal HMAC(csrf_seed, session_id) (constant-time comparison)."""
    submitted = request.headers.get(CSRF_HEADER, "")
    expected = csrf_token(principal.session.csrf_seed, principal.session.id)
    if not secure_compare(submitted, expected):
        raise ApiError(403, "CSRF_REJECTED")


def require_reauth(scope: ReauthScope) -> Callable[..., Awaitable[None]]:
    """Dependency that spends one re-authentication of `scope` (403 REAUTH_REQUIRED)."""

    async def dependency(
        auth: Auth,
        principal: CurrentPrincipal,
        _csrf: Annotated[None, Depends(require_csrf)],
    ) -> None:
        await auth.consume_reauth(principal, scope)

    return dependency


def require_role(*roles: str) -> Callable[..., Awaitable[Principal]]:
    """Dependency that admits only users with one of `roles` (403 FORBIDDEN)."""

    async def dependency(principal: CurrentPrincipal) -> Principal:
        if principal.user.role not in roles:
            raise ApiError(403, "FORBIDDEN")
        return principal

    return dependency
