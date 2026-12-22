"""Auth endpoints (C5, auth group)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.cookies import SESSION_COOKIE, clear_session, send_session
from app.api.deps import (
    Auth,
    Client,
    CurrentPrincipal,
    SetupPrincipal,
    require_csrf,
    require_same_origin,
)
from app.api.v1 import API_PREFIX
from app.core.errors import ApiError
from app.services.auth.passwords import MAX_LENGTH
from app.services.auth.service import ReauthScope
from app.services.auth.totp import CODE_PATTERN

router = APIRouter(prefix=f"{API_PREFIX}/auth")

_SAME_ORIGIN: Final = [Depends(require_same_origin)]
_CSRF: Final = [Depends(require_csrf)]

Email = Annotated[str, Field(min_length=3, max_length=254)]
Password = Annotated[str, Field(min_length=1, max_length=MAX_LENGTH)]
Code = Annotated[str, Field(pattern=CODE_PATTERN)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginBody(_Body):
    email: Email
    password: Password


class LoginReply(BaseModel):
    token: str
    expires_in: int
    totp_required: bool


class LoginTotpBody(_Body):
    token: Annotated[str, Field(min_length=1, max_length=128)]
    code: Code | None = None


class RecoveryBody(_Body):
    email: Email
    password: Password
    recovery_code: Annotated[str, Field(min_length=1, max_length=64)]


class ReauthBody(_Body):
    password: Password
    totp_code: Code
    scope: ReauthScope


class ReauthReply(BaseModel):
    scope: ReauthScope
    reauth_until: datetime


class TotpVerifyBody(_Body):
    """Two consecutive codes, oldest first."""

    first_code: Code
    second_code: Code


class EnrollReply(BaseModel):
    secret: str
    otpauth_uri: str


class RecoveryCodesReply(BaseModel):
    recovery_codes: list[str]


class PasswordBody(_Body):
    current_password: Password
    new_password: Password


class MeReply(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    must_change_password: bool
    totp_enabled: bool
    setup_required: bool


class SessionItem(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    abs_expires_at: datetime
    current: bool


class SessionsReply(BaseModel):
    sessions: list[SessionItem]


@router.post("/login", dependencies=_SAME_ORIGIN)
async def login(body: LoginBody, auth: Auth, client: Client) -> LoginReply:
    step = await auth.login(body.email, body.password, client)
    return LoginReply(
        token=step.token, expires_in=step.expires_in, totp_required=step.totp_required
    )


def _me(principal: SetupPrincipal) -> MeReply:
    user = principal.user
    return MeReply(
        id=user.id,
        email=user.email,
        role=user.role,
        must_change_password=user.must_change_password,
        totp_enabled=user.totp_enabled,
        setup_required=user.setup_pending,
    )


@router.post("/login/totp", dependencies=_SAME_ORIGIN)
async def login_totp(body: LoginTotpBody, request: Request, auth: Auth, client: Client) -> MeReply:
    principal = await auth.login_totp(
        body.token, body.code, client, old_token=request.cookies.get(SESSION_COOKIE)
    )
    send_session(request, principal)
    return _me(principal)


@router.post("/recovery/use", dependencies=_SAME_ORIGIN, status_code=204)
async def recovery_use(body: RecoveryBody, auth: Auth, client: Client) -> None:
    await auth.use_recovery(body.email, body.password, body.recovery_code, client)


@router.post("/logout", dependencies=_CSRF, status_code=204)
async def logout(request: Request, auth: Auth, principal: SetupPrincipal) -> None:
    await auth.logout(principal)
    clear_session(request)


@router.get("/me")
async def me(principal: SetupPrincipal) -> MeReply:
    return _me(principal)


@router.post("/totp/enroll", dependencies=_CSRF)
async def totp_enroll(auth: Auth, principal: SetupPrincipal) -> EnrollReply:
    enrollment = await auth.enroll_totp(principal)
    return EnrollReply(secret=enrollment.secret, otpauth_uri=enrollment.uri)


@router.post("/totp/verify", dependencies=_CSRF)
async def totp_verify(
    body: TotpVerifyBody, auth: Auth, principal: SetupPrincipal
) -> RecoveryCodesReply:
    codes = await auth.verify_totp(principal, body.first_code, body.second_code)
    return RecoveryCodesReply(recovery_codes=codes)


@router.post("/password/change", dependencies=_CSRF, status_code=204)
async def password_change(body: PasswordBody, auth: Auth, principal: SetupPrincipal) -> None:
    await auth.change_password(principal, body.current_password, body.new_password)


@router.post("/reauth", dependencies=_CSRF)
async def reauth(
    body: ReauthBody, request: Request, auth: Auth, principal: CurrentPrincipal
) -> ReauthReply:
    fresh = await auth.reauth(principal, body.password, body.totp_code, body.scope)
    send_session(request, fresh)
    return ReauthReply.model_validate(
        {"scope": body.scope, "reauth_until": fresh.session.reauth_until}
    )


@router.get("/sessions")
async def sessions(auth: Auth, principal: CurrentPrincipal) -> SessionsReply:
    rows = await auth.list_sessions(principal)
    return SessionsReply(sessions=[SessionItem.model_validate(row) for row in rows])


@router.delete("/sessions/{session_id}", dependencies=_CSRF, status_code=204)
async def revoke_session(
    session_id: uuid.UUID, request: Request, auth: Auth, principal: CurrentPrincipal
) -> None:
    """The own session ends like a logout; another one needs a re-authentication."""
    if session_id == principal.session.id:
        await auth.logout(principal)
        clear_session(request)
        return
    if not await auth.owned_session(principal, session_id):
        raise ApiError(404, "NOT_FOUND")
    await auth.consume_reauth(principal, ReauthScope.REVOKE_OTHER_SESSION)
    await auth.revoke(principal, session_id)
