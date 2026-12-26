"""Persistence contract of the auth service (C2 tables, C4 rules).

AuthStore.begin() opens one transaction. Audit events queued with audit() are appended
when the transaction ends successfully, as its last statements, so a state change and its
audit row are committed together. app.db.authstore implements this on PostgreSQL.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol

from app.core.crypto.columns import Sealed
from app.services.audit import AuditEvent

#: How far the clock may go back before a session counts as one from the future.
CLOCK_TOLERANCE: Final = timedelta(minutes=2)


@dataclass(frozen=True)
class UserRecord:
    id: uuid.UUID
    email: str
    password_hash: str
    must_change_password: bool
    totp_secret_enc: Sealed | None
    totp_enabled: bool
    totp_last_step: int
    role: str
    is_active: bool

    @property
    def setup_pending(self) -> bool:
        """First login: password change and TOTP enrollment come first (C4)."""
        return self.must_change_password or not self.totp_enabled


@dataclass(frozen=True)
class SessionRecord:
    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: bytes
    csrf_seed: bytes
    ip_hash: bytes | None
    ua_hash: bytes | None
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    abs_expires_at: datetime
    revoked_at: datetime | None = None
    reauth_until: datetime | None = None
    reauth_scope: str | None = None

    def active(self, now: datetime) -> bool:
        """Not revoked, not expired, and not from the future.

        After the clock was set back, both expiry times would lie further away than C4 allows,
        so such a session ends (CH-9).
        """
        in_time = self.last_seen_at - CLOCK_TOLERANCE <= now < self.idle_expires_at
        return self.revoked_at is None and in_time and now < self.abs_expires_at


@dataclass(frozen=True)
class PreauthRecord:
    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: bytes
    ip_hash: bytes | None
    ua_hash: bytes | None
    expires_at: datetime
    used_at: datetime | None = None


class AuthTx(Protocol):
    """Statements inside one transaction."""

    async def user_by_email(self, email: str) -> UserRecord | None: ...

    async def user_by_id(self, user_id: uuid.UUID) -> UserRecord | None: ...

    async def owner_exists(self) -> bool: ...

    async def insert_user(self, user: UserRecord) -> None: ...

    async def update_user(self, user_id: uuid.UUID, values: Mapping[str, object]) -> None: ...

    async def advance_totp(self, user_id: uuid.UUID, step: int) -> bool:
        """Set totp_last_step only if `step` is strictly greater (replay protection)."""
        ...

    async def replace_recovery_codes(self, user_id: uuid.UUID, hashes: Sequence[str]) -> None: ...

    async def unused_recovery_codes(self, user_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]: ...

    async def use_recovery_code(self, code_id: uuid.UUID, now: datetime) -> bool: ...

    async def insert_preauth(self, row: PreauthRecord) -> None: ...

    async def preauth_by_hash(self, value: bytes) -> PreauthRecord | None: ...

    async def use_preauth(self, preauth_id: uuid.UUID, now: datetime) -> bool: ...

    async def void_preauth(self, user_id: uuid.UUID, now: datetime) -> None: ...

    async def insert_session(self, row: SessionRecord) -> None: ...

    async def session_by_hash(self, value: bytes) -> SessionRecord | None: ...

    async def session_by_id(self, session_id: uuid.UUID) -> SessionRecord | None: ...

    async def sessions_of(self, user_id: uuid.UUID) -> list[SessionRecord]: ...

    async def update_session(self, session_id: uuid.UUID, values: Mapping[str, object]) -> None: ...

    async def rotate_session(self, session_id: uuid.UUID, old: bytes, new: bytes) -> bool:
        """Replace the token hash only if it is still `old`."""
        ...

    async def revoke_sessions(
        self, user_id: uuid.UUID, now: datetime, *, keep: uuid.UUID | None = None
    ) -> list[uuid.UUID]: ...

    async def revoke_session(self, session_id: uuid.UUID, now: datetime) -> bool: ...

    async def consume_reauth(self, session_id: uuid.UUID, scope: str, now: datetime) -> bool:
        """Clear a valid re-auth of exactly this scope; False when there is none."""
        ...

    async def locked_until(self, keys: Sequence[str]) -> datetime | None:
        """Latest lock end among the keys."""
        ...

    async def add_failure(self, key: str, now: datetime) -> int:
        """Count one failure atomically and return the new total."""
        ...

    async def set_lock(self, key: str, until: datetime) -> None: ...

    async def clear_throttle(self, keys: Sequence[str]) -> None: ...

    def audit(self, event: AuditEvent) -> None: ...


class AuthStore(Protocol):
    def begin(self) -> AbstractAsyncContextManager[AuthTx]: ...
