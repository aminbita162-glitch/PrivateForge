"""Login, TOTP, recovery, re-authentication and session control (C4, C5 auth group)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from enum import StrEnum
from typing import Final

import structlog

from app.core.clock import Clock
from app.core.crypto.columns import ColumnRef, EncryptedText
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent
from app.services.auth import recovery, throttle, totp
from app.services.auth.passwords import Hasher, policy_problems
from app.services.auth.sessions import Principal, SessionManager
from app.services.auth.store import AuthStore, AuthTx, PreauthRecord, UserRecord
from app.services.auth.tokens import ClientInfo, Fingerprinter, ip_key, new_token, token_hash

log = structlog.get_logger("app.auth")

PREAUTH_LIFETIME: Final = timedelta(minutes=5)
REAUTH_LIFETIME: Final = timedelta(minutes=5)
#: Every credential check answers no faster than this (C4: constant minimum time);
#: above the 250-500 ms target of one Argon2id verification.
MIN_RESPONSE_S: Final = 0.75


class ReauthScope(StrEnum):
    """Scopes of C4; one re-authentication allows one operation of one scope."""

    EXPORT = "export"
    PURGE = "purge"
    ROTATE_KEYS = "rotate_keys"
    REVOKE_OTHER_SESSION = "revoke_other_session"
    POLICY_CHANGE = "policy_change"
    BUDGET_OVERRIDE = "budget_override"
    DUAL_CONTROL = "dual_control"


class ResponsePad:
    """Delays an answer until MIN_RESPONSE_S after its start; `sleep` is injectable."""

    def __init__(self, clock: Clock, minimum: float = MIN_RESPONSE_S) -> None:
        self._clock = clock
        self._minimum = minimum
        self.sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    def start(self) -> float:
        return self._clock.monotonic()

    async def finish(self, started: float) -> None:
        remaining = self._minimum - (self._clock.monotonic() - started)
        if remaining > 0:
            await self.sleep(remaining)


@dataclass(frozen=True)
class LoginStep:
    """First factor accepted."""

    token: str
    expires_in: int
    totp_required: bool


@dataclass(frozen=True)
class Enrollment:
    secret: str
    uri: str


class _RejectedError(Exception):
    """Rolls back a transaction whose single-use value was already spent."""


def invalid_credentials() -> ApiError:
    """The one answer to every wrong or unknown credential."""
    return ApiError(401, "INVALID_CREDENTIALS")


@dataclass(frozen=True)
class AuthParts:
    """Collaborators of the service."""

    store: AuthStore
    clock: Clock
    hasher: Hasher
    fingerprints: Fingerprinter
    keys: KeyService
    new_id: Callable[[], uuid.UUID]


class AuthService:
    def __init__(self, parts: AuthParts) -> None:
        self._store = parts.store
        self._clock = parts.clock
        self._hasher = parts.hasher
        self._keys = parts.keys
        self._new_id = parts.new_id
        self.fingerprints = parts.fingerprints
        self.sessions = SessionManager(parts.store, parts.clock, parts.new_id)
        self.pad = ResponsePad(parts.clock)
        self._attempts = throttle.KeyedLocks()

    # -- login -------------------------------------------------------------

    async def login(self, email: str, password: str, client: ClientInfo) -> LoginStep:
        """Step 1: password => pre-auth token."""
        started = self.pad.start()
        try:
            async with self._attempts.hold(self.fingerprints.account_key(email)):
                user = await self._first_factor(email, password, client)
                return await self._issue_preauth(user, client)
        finally:
            await self.pad.finish(started)

    async def _first_factor(self, email: str, password: str, client: ClientInfo) -> UserRecord:
        """Lock check and password check; unknown users run the same verification."""
        keys = [self.fingerprints.account_key(email), ip_key(client)]
        async with self._store.begin() as tx:
            await self._refuse_locked(tx, keys)
            user = await tx.user_by_email(email)
        known = user if user is not None and user.is_active else None
        stored = known.password_hash if known is not None else self._hasher.dummy_hash
        matches = await self._hasher.verify(stored, password)
        if known is None or not matches:
            await self._fail(keys, client, known, target="password")
            raise invalid_credentials()
        return known

    async def _issue_preauth(self, user: UserRecord, client: ClientInfo) -> LoginStep:
        token = new_token()
        async with self._store.begin() as tx:
            await tx.insert_preauth(
                PreauthRecord(
                    id=self._new_id(),
                    user_id=user.id,
                    token_hash=token_hash(token),
                    ip_hash=client.ip_hash,
                    ua_hash=client.ua_hash,
                    expires_at=self._clock.now() + PREAUTH_LIFETIME,
                )
            )
        return LoginStep(token, int(PREAUTH_LIFETIME.total_seconds()), user.totp_enabled)

    async def login_totp(
        self, token: str, code: str | None, client: ClientInfo, *, old_token: str | None = None
    ) -> Principal:
        """Step 2: pre-auth token and TOTP code => session.

        An account without TOTP (first login, after recovery) gets a session that can only
        finish its setup. A session cookie sent along is revoked: it never survives a login.
        """
        started = self.pad.start()
        try:
            return await self._login_totp(token, code, client, old_token)
        finally:
            await self.pad.finish(started)

    async def _login_totp(
        self, token: str, code: str | None, client: ClientInfo, old_token: str | None
    ) -> Principal:
        async with self._store.begin() as tx:
            await self._refuse_locked(tx, [ip_key(client)])
            preauth = await tx.preauth_by_hash(token_hash(token))
            user = None if preauth is None else await tx.user_by_id(preauth.user_id)
        if preauth is None or user is None or not self._preauth_valid(preauth, client):
            await self._fail([ip_key(client)], client, None, target="preauth")
            raise invalid_credentials()
        keys = [self.fingerprints.account_key(user.email), ip_key(client)]
        async with self._attempts.hold(keys[0]):
            async with self._store.begin() as tx:
                await self._refuse_locked(tx, keys)
                user = await tx.user_by_id(preauth.user_id)
            if user is None or not user.is_active:
                raise invalid_credentials()
            step = self._totp_step(user, code)
            if user.totp_enabled and step is None:
                await self._fail(keys, client, user, target="totp")
                raise invalid_credentials()
            try:
                async with self._store.begin() as tx:
                    if not await tx.use_preauth(preauth.id, self._clock.now()):
                        raise _RejectedError
                    if step is not None and not await tx.advance_totp(user.id, step):
                        raise _RejectedError
                    if old_token is not None:
                        await self._revoke_presented(tx, old_token, client)
                    principal = await self.sessions.create(tx, user, client)
                    await tx.update_user(user.id, {"last_login_at": self._clock.now()})
                    await tx.clear_throttle(keys)
                    target = str(principal.session.id)
                    self._audit(tx, Action.LOGIN_SUCCESS, user, client, target)
            except _RejectedError:
                await self._fail(keys, client, user, target="totp")
                raise invalid_credentials() from None
        log.info("auth.login")
        return principal

    def _preauth_valid(self, row: PreauthRecord, client: ClientInfo) -> bool:
        return (
            row.used_at is None
            and self._clock.now() < row.expires_at
            and row.ip_hash == client.ip_hash
            and row.ua_hash == client.ua_hash
        )

    async def _revoke_presented(self, tx: AuthTx, token: str, client: ClientInfo) -> None:
        old = await tx.session_by_hash(token_hash(token))
        if old is not None and await tx.revoke_session(old.id, self._clock.now()):
            self.sessions.forget(old.id)
            tx.audit(AuditEvent(Action.SESSION_REVOKED, old.user_id, str(old.id), client.ip_hash))

    # -- recovery ----------------------------------------------------------

    async def use_recovery(self, email: str, password: str, code: str, client: ClientInfo) -> None:
        """Consume a code: TOTP off, all sessions revoked, enrollment forced at next login."""
        started = self.pad.start()
        try:
            async with self._attempts.hold(self.fingerprints.account_key(email)):
                await self._use_recovery(email, password, code, client)
        finally:
            await self.pad.finish(started)

    async def _use_recovery(self, email: str, password: str, code: str, client: ClientInfo) -> None:
        user = await self._first_factor(email, password, client)
        keys = [self.fingerprints.account_key(email), ip_key(client)]
        code_id = await self._matching_recovery_code(user, code)
        now = self._clock.now()
        try:
            async with self._store.begin() as tx:
                if code_id is None or not await tx.use_recovery_code(code_id, now):
                    raise _RejectedError
                await reset_totp(tx, user.id)
                self._audit(tx, Action.RECOVERY_USED, user, client, None)
                await self._revoke_all(tx, user, client)
                await tx.clear_throttle(keys)
        except _RejectedError:
            await self._fail(keys, client, user, target="recovery")
            raise invalid_credentials() from None

    async def _matching_recovery_code(self, user: UserRecord, code: str) -> uuid.UUID | None:
        if not user.totp_enabled:
            return None
        async with self._store.begin() as tx:
            candidates = await tx.unused_recovery_codes(user.id)
        submitted = recovery.canonical(code)
        for code_id, stored in candidates:
            if await self._hasher.verify(stored, submitted):
                return code_id
        return None

    # -- account setup -----------------------------------------------------

    async def enroll_totp(self, principal: Principal) -> Enrollment:
        """New secret, stored encrypted; TOTP stays disabled until it is verified."""
        user = principal.user
        if user.totp_enabled:
            raise ApiError(409, "TOTP_ALREADY_ENABLED")
        secret = totp.new_secret()
        ref = ColumnRef("users", "totp_secret_enc", user.id, self._keys.active_global())
        sealed = await EncryptedText.seal(self._keys, ref, secret)
        async with self._store.begin() as tx:
            await tx.update_user(user.id, {"totp_secret_enc": sealed})
        return Enrollment(secret=secret, uri=totp.provisioning_uri(secret, user.email))

    async def verify_totp(self, principal: Principal, first: str, second: str) -> list[str]:
        """Two consecutive codes enable TOTP; returns the recovery codes (shown once)."""
        user = principal.user
        secret = self._totp_secret(user)
        if user.totp_enabled or secret is None:
            raise ApiError(409, "TOTP_NOT_PENDING")
        step = totp.consecutive_step(secret, first, second, self._clock.now())
        if step is None:
            raise ApiError(400, "TOTP_CODES_REJECTED")
        codes = recovery.new_codes()
        hashes = [await self._hasher.hash(recovery.canonical(code)) for code in codes]
        async with self._store.begin() as tx:
            if not await tx.advance_totp(user.id, step):
                raise ApiError(400, "TOTP_CODES_REJECTED")
            await tx.update_user(user.id, {"totp_enabled": True})
            await tx.replace_recovery_codes(user.id, hashes)
            self._audit(tx, Action.TOTP_ENABLED, user, principal.client, None)
        return codes

    async def change_password(self, principal: Principal, current: str, new: str) -> None:
        """Checks the current password and the policy; ends every other session."""
        user = principal.user
        client = principal.client
        keys = [self.fingerprints.account_key(user.email), ip_key(client)]
        async with self._attempts.hold(keys[0]):
            async with self._store.begin() as tx:
                await self._refuse_locked(tx, keys)
            if not await self._hasher.verify(user.password_hash, current):
                await self._fail(keys, client, user, target="password_change")
                raise invalid_credentials()
            problems = policy_problems(new, user_inputs=[user.email])
            if await self._hasher.verify(user.password_hash, new):
                problems.append("UNCHANGED")
            if problems:
                raise ApiError(422, "PASSWORD_POLICY", details=problems)
            stored = await self._hasher.hash(new)
            async with self._store.begin() as tx:
                await tx.update_user(
                    user.id, {"password_hash": stored, "must_change_password": False}
                )
                self._audit(tx, Action.CREDENTIAL_CHANGED, user, client, None)
                await self._revoke_all(tx, user, client, keep=principal.session.id)

    # -- re-authentication -------------------------------------------------

    async def reauth(
        self, principal: Principal, password: str, code: str, scope: ReauthScope
    ) -> Principal:
        """Password and a fresh TOTP code allow one operation of `scope` for 5 minutes."""
        user = principal.user
        client = principal.client
        keys = [self.fingerprints.account_key(user.email), ip_key(client)]
        async with self._attempts.hold(keys[0]):
            async with self._store.begin() as tx:
                await self._refuse_locked(tx, keys)
            matches = await self._hasher.verify(user.password_hash, password)
            step = self._totp_step(user, code)
            until = self._clock.now() + REAUTH_LIFETIME
            try:
                async with self._store.begin() as tx:
                    if not matches or step is None or not await tx.advance_totp(user.id, step):
                        raise _RejectedError
                    token = await self.sessions.rotate(tx, principal.session)
                    if token is None:
                        raise ApiError(409, "SESSION_ROTATED")
                    await tx.update_session(
                        principal.session.id, {"reauth_until": until, "reauth_scope": scope.value}
                    )
                    await tx.clear_throttle(keys)
                    self._audit(tx, Action.REAUTH_SUCCESS, user, client, scope.value)
            except _RejectedError:
                await self._fail(
                    keys, client, user, target=scope.value, action=Action.REAUTH_FAILURE
                )
                raise invalid_credentials() from None
        self.sessions.mark_rotated(principal.session.id)
        session = replace(principal.session, reauth_until=until, reauth_scope=scope.value)
        return replace(principal, session=session, new_token=token)

    async def consume_reauth(self, principal: Principal, scope: ReauthScope) -> None:
        """Spend the re-authentication of this scope, or 403 REAUTH_REQUIRED."""
        spent = False
        if not principal.grace:
            async with self._store.begin() as tx:
                spent = await tx.consume_reauth(
                    principal.session.id, scope.value, self._clock.now()
                )
        if not spent:
            raise ApiError(403, "REAUTH_REQUIRED", details={"scope": scope.value})

    async def disable_totp(self, user_id: uuid.UUID, client: ClientInfo) -> None:
        """An executed operation of dual control: enrollment is forced at the next login."""
        async with self._store.begin() as tx:
            user = await tx.user_by_id(user_id)
            if user is None:
                raise ApiError(404, "NOT_FOUND")
            await reset_totp(tx, user.id)
            self._audit(tx, Action.TOTP_DISABLED, user, client, None)
            await self._revoke_all(tx, user, client)

    # -- sessions ----------------------------------------------------------

    async def logout(self, principal: Principal) -> None:
        await self.revoke(principal, principal.session.id)

    async def owned_session(self, principal: Principal, session_id: uuid.UUID) -> bool:
        """True when session_id is an active session of the caller."""
        now = self._clock.now()
        async with self._store.begin() as tx:
            session = await tx.session_by_id(session_id)
        return session is not None and session.user_id == principal.user.id and session.active(now)

    async def revoke(self, principal: Principal, session_id: uuid.UUID) -> None:
        async with self._store.begin() as tx:
            if await tx.revoke_session(session_id, self._clock.now()):
                self._audit(
                    tx, Action.SESSION_REVOKED, principal.user, principal.client, str(session_id)
                )
        self.sessions.forget(session_id)

    async def list_sessions(self, principal: Principal) -> list[dict[str, object]]:
        now = self._clock.now()
        async with self._store.begin() as tx:
            rows = await tx.sessions_of(principal.user.id)
        return [
            {
                "id": row.id,
                "created_at": row.created_at,
                "last_seen_at": row.last_seen_at,
                "idle_expires_at": row.idle_expires_at,
                "abs_expires_at": row.abs_expires_at,
                "current": row.id == principal.session.id,
            }
            for row in rows
            if row.active(now)
        ]

    # -- helpers -----------------------------------------------------------

    async def _refuse_locked(self, tx: AuthTx, keys: Sequence[str]) -> None:
        seconds = await throttle.seconds_locked(tx, keys, self._clock.now())
        if seconds:
            raise ApiError(429, "RATE_LIMITED", headers={"Retry-After": str(seconds)})

    async def _fail(
        self,
        keys: Sequence[str],
        client: ClientInfo,
        user: UserRecord | None,
        *,
        target: str,
        action: Action = Action.LOGIN_FAILURE,
    ) -> None:
        """Count and audit a failure; committed before the error is raised."""
        actor = None if user is None else user.id
        async with self._store.begin() as tx:
            locked = await throttle.record_failure(tx, keys, self._clock.now())
            tx.audit(AuditEvent(action, actor, target, client.ip_hash))
            for key in locked:
                kind = "account" if key.startswith("acct:") else "ip"
                tx.audit(AuditEvent(Action.LOCKOUT, actor, kind, client.ip_hash))

    def _totp_secret(self, user: UserRecord) -> str | None:
        if user.totp_secret_enc is None:
            return None
        return EncryptedText.open(
            self._keys,
            table="users",
            column="totp_secret_enc",
            row_id=user.id,
            sealed=user.totp_secret_enc,
        )

    def _totp_step(self, user: UserRecord, code: str | None) -> int | None:
        if not user.totp_enabled or code is None:
            return None
        secret = self._totp_secret(user)
        if secret is None:
            return None
        return totp.matching_step(secret, code, self._clock.now(), user.totp_last_step)

    async def _revoke_all(
        self, tx: AuthTx, user: UserRecord, client: ClientInfo, *, keep: uuid.UUID | None = None
    ) -> None:
        now = self._clock.now()
        await tx.void_preauth(user.id, now)
        for session_id in await tx.revoke_sessions(user.id, now, keep=keep):
            self.sessions.forget(session_id)
            self._audit(tx, Action.SESSION_REVOKED, user, client, str(session_id))

    @staticmethod
    def _audit(
        tx: AuthTx, action: Action, user: UserRecord, client: ClientInfo, target: str | None
    ) -> None:
        tx.audit(AuditEvent(action, user.id, target, client.ip_hash))


async def reset_totp(tx: AuthTx, user_id: uuid.UUID) -> None:
    """TOTP off and its secret and recovery codes gone (recovery, pfctl admin totp-reset)."""
    await tx.update_user(user_id, {"totp_enabled": False, "totp_secret_enc": None})
    await tx.replace_recovery_codes(user_id, [])
