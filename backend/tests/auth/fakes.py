"""In-memory AuthStore: the protocol twin of app.db.authstore.SqlAuthStore.

A transaction works on copies of the tables and publishes them on success, so a rolled
back unit of work leaves nothing behind. Audit rows are chained with the real functions.
The SQL implementation is covered by tests/auth against PostgreSQL.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from typing import Any

from app.core.clock import Clock
from app.services.audit import AuditEvent, AuditRow, ChainVerifier, row_hash
from app.services.auth.store import PreauthRecord, SessionRecord, UserRecord


@dataclass
class Tables:
    users: dict[uuid.UUID, UserRecord] = field(default_factory=dict)
    codes: dict[uuid.UUID, tuple[uuid.UUID, str, datetime | None]] = field(default_factory=dict)
    preauth: dict[uuid.UUID, PreauthRecord] = field(default_factory=dict)
    sessions: dict[uuid.UUID, SessionRecord] = field(default_factory=dict)
    throttle: dict[str, tuple[int, datetime | None]] = field(default_factory=dict)

    def copy(self) -> Tables:
        return Tables(**{item.name: dict(getattr(self, item.name)) for item in fields(self)})


class MemoryAuthTx:
    def __init__(self, tables: Tables) -> None:
        self.t = tables
        self.events: list[AuditEvent] = []

    async def user_by_email(self, email: str) -> UserRecord | None:
        return next((u for u in self.t.users.values() if u.email.lower() == email.lower()), None)

    async def user_by_id(self, user_id: uuid.UUID) -> UserRecord | None:
        return self.t.users.get(user_id)

    async def owner_exists(self) -> bool:
        return any(u.role == "owner" for u in self.t.users.values())

    async def insert_user(self, user: UserRecord) -> None:
        self.t.users[user.id] = user

    async def update_user(self, user_id: uuid.UUID, values: Mapping[str, object]) -> None:
        changes: dict[str, Any] = {k: v for k, v in values.items() if k != "last_login_at"}
        self.t.users[user_id] = replace(self.t.users[user_id], **changes)

    async def advance_totp(self, user_id: uuid.UUID, step: int) -> bool:
        user = self.t.users[user_id]
        if user.totp_last_step >= step:
            return False
        self.t.users[user_id] = replace(user, totp_last_step=step)
        return True

    async def replace_recovery_codes(self, user_id: uuid.UUID, hashes: Sequence[str]) -> None:
        self.t.codes = {k: v for k, v in self.t.codes.items() if v[0] != user_id}
        for value in hashes:
            self.t.codes[uuid.uuid4()] = (user_id, value, None)

    async def unused_recovery_codes(self, user_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
        return [(k, v[1]) for k, v in self.t.codes.items() if v[0] == user_id and v[2] is None]

    async def use_recovery_code(self, code_id: uuid.UUID, now: datetime) -> bool:
        owner, value, used = self.t.codes[code_id]
        self.t.codes[code_id] = (owner, value, used or now)
        return used is None

    async def insert_preauth(self, row: PreauthRecord) -> None:
        self.t.preauth[row.id] = row

    async def preauth_by_hash(self, value: bytes) -> PreauthRecord | None:
        return next((p for p in self.t.preauth.values() if p.token_hash == value), None)

    async def use_preauth(self, preauth_id: uuid.UUID, now: datetime) -> bool:
        row = self.t.preauth[preauth_id]
        self.t.preauth[preauth_id] = replace(row, used_at=row.used_at or now)
        return row.used_at is None

    async def void_preauth(self, user_id: uuid.UUID, now: datetime) -> None:
        for row in list(self.t.preauth.values()):
            if row.user_id == user_id:
                await self.use_preauth(row.id, now)

    async def insert_session(self, row: SessionRecord) -> None:
        self.t.sessions[row.id] = row

    async def session_by_hash(self, value: bytes) -> SessionRecord | None:
        return next((s for s in self.t.sessions.values() if s.token_hash == value), None)

    async def session_by_id(self, session_id: uuid.UUID) -> SessionRecord | None:
        return self.t.sessions.get(session_id)

    async def sessions_of(self, user_id: uuid.UUID) -> list[SessionRecord]:
        rows = self.t.sessions.values()
        return [s for s in rows if s.user_id == user_id and s.revoked_at is None]

    async def update_session(self, session_id: uuid.UUID, values: Mapping[str, object]) -> None:
        changes: dict[str, Any] = dict(values)
        self.t.sessions[session_id] = replace(self.t.sessions[session_id], **changes)

    async def rotate_session(self, session_id: uuid.UUID, old: bytes, new: bytes) -> bool:
        row = self.t.sessions[session_id]
        if row.token_hash != old:
            return False
        self.t.sessions[session_id] = replace(row, token_hash=new)
        return True

    async def revoke_sessions(
        self, user_id: uuid.UUID, now: datetime, *, keep: uuid.UUID | None = None
    ) -> list[uuid.UUID]:
        ids = [s.id for s in await self.sessions_of(user_id) if s.id != keep]
        for session_id in ids:
            await self.revoke_session(session_id, now)
        return ids

    async def revoke_session(self, session_id: uuid.UUID, now: datetime) -> bool:
        row = self.t.sessions[session_id]
        self.t.sessions[session_id] = replace(row, revoked_at=row.revoked_at or now)
        return row.revoked_at is None

    async def consume_reauth(self, session_id: uuid.UUID, scope: str, now: datetime) -> bool:
        row = self.t.sessions[session_id]
        if row.reauth_scope != scope or row.reauth_until is None or row.reauth_until <= now:
            return False
        self.t.sessions[session_id] = replace(row, reauth_until=None, reauth_scope=None)
        return True

    async def locked_until(self, keys: Sequence[str]) -> datetime | None:
        ends = [self.t.throttle[key][1] for key in keys if key in self.t.throttle]
        return max((end for end in ends if end is not None), default=None)

    async def add_failure(self, key: str, now: datetime) -> int:
        failures, until = self.t.throttle.get(key, (0, None))
        self.t.throttle[key] = (failures + 1, until)
        return failures + 1

    async def set_lock(self, key: str, until: datetime) -> None:
        self.t.throttle[key] = (self.t.throttle[key][0], until)

    async def clear_throttle(self, keys: Sequence[str]) -> None:
        for key in keys:
            self.t.throttle.pop(key, None)

    def audit(self, event: AuditEvent) -> None:
        self.events.append(event)


class MemoryAuthStore:
    def __init__(self, clock: Clock) -> None:
        self.tables = Tables()
        self.audit_rows: list[tuple[AuditRow, bytes]] = []
        self._clock = clock
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[MemoryAuthTx]:
        async with self._lock:
            tx = MemoryAuthTx(self.tables.copy())
            yield tx
            self.tables = tx.t
            for event in tx.events:
                self._append(event)

    def _append(self, event: AuditEvent) -> None:
        row = AuditRow(
            id=len(self.audit_rows) + 1,
            ts=self._clock.now(),
            actor=event.actor,
            action=event.action.value,
            target=event.target,
            ip_hash=event.ip_hash,
            prev_hash=self.audit_rows[-1][1] if self.audit_rows else None,
        )
        self.audit_rows.append((row, row_hash(row)))

    def actions(self) -> list[str]:
        """Recorded actions; the chain is verified on every read."""
        verifier = ChainVerifier()
        for row, stored in self.audit_rows:
            verifier.feed(row, stored)
        assert verifier.report().ok
        return [row.action for row, _ in self.audit_rows]
