"""AuthStore on PostgreSQL (C2 identity tables), SQLAlchemy Core with bound parameters.

Runs as pf_app. Single-use values (pre-auth tokens, recovery codes, TOTP steps, re-auth)
are spent by conditional UPDATE statements, so two requests can never both succeed.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Final

from sqlalchemy import CursorResult, Select, Table, Update, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Clock
from app.db.auditlog import append_events
from app.db.models import metadata
from app.db.uuid7 import new_id
from app.services.audit import AuditEvent
from app.services.auth.store import PreauthRecord, SessionRecord, UserRecord

_USERS: Final = metadata.tables["users"]
_CODES: Final = metadata.tables["recovery_codes"]
_SESSIONS: Final = metadata.tables["sessions"]
_PREAUTH: Final = metadata.tables["preauth_tokens"]
_THROTTLE: Final = metadata.tables["auth_throttle"]


def _columns(table: Table, record: type[Any]) -> Select[Any]:
    return select(*(table.c[name] for name in record.__dataclass_fields__))


def _values(record: UserRecord | SessionRecord | PreauthRecord) -> dict[str, Any]:
    return {name: getattr(record, name) for name in record.__dataclass_fields__}


class SqlAuthTx:
    """AuthTx on one connection with an open transaction."""

    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn
        self.events: list[AuditEvent] = []

    async def _one(self, query: Select[Any]) -> dict[str, Any] | None:
        row = (await self._conn.execute(query)).mappings().first()
        return None if row is None else dict(row)

    async def _changed(self, statement: Update) -> bool:
        result: CursorResult[Any] = await self._conn.execute(statement)
        return result.rowcount == 1

    # -- users ---------------------------------------------------------------

    async def user_by_email(self, email: str) -> UserRecord | None:
        row = await self._one(_columns(_USERS, UserRecord).where(_USERS.c.email == email))
        return None if row is None else UserRecord(**row)

    async def user_by_id(self, user_id: uuid.UUID) -> UserRecord | None:
        row = await self._one(_columns(_USERS, UserRecord).where(_USERS.c.id == user_id))
        return None if row is None else UserRecord(**row)

    async def owner_exists(self) -> bool:
        query = select(_USERS.c.id).where(_USERS.c.role == "owner").limit(1)
        return await self._one(query) is not None

    async def insert_user(self, user: UserRecord) -> None:
        await self._conn.execute(insert(_USERS).values(_values(user)))

    async def update_user(self, user_id: uuid.UUID, values: Mapping[str, object]) -> None:
        await self._conn.execute(update(_USERS).where(_USERS.c.id == user_id).values(dict(values)))

    async def advance_totp(self, user_id: uuid.UUID, step: int) -> bool:
        return await self._changed(
            update(_USERS)
            .where(_USERS.c.id == user_id, _USERS.c.totp_last_step < step)
            .values(totp_last_step=step)
        )

    # -- recovery codes ------------------------------------------------------

    async def replace_recovery_codes(self, user_id: uuid.UUID, hashes: Sequence[str]) -> None:
        await self._conn.execute(delete(_CODES).where(_CODES.c.user_id == user_id))
        for value in hashes:
            row = {"id": new_id(), "user_id": user_id, "code_hash": value}
            await self._conn.execute(insert(_CODES).values(row))

    async def unused_recovery_codes(self, user_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
        rows = await self._conn.execute(
            select(_CODES.c.id, _CODES.c.code_hash)
            .where(_CODES.c.user_id == user_id, _CODES.c.used_at.is_(None))
            .order_by(_CODES.c.id)
        )
        return [(row[0], str(row[1])) for row in rows]

    async def use_recovery_code(self, code_id: uuid.UUID, now: datetime) -> bool:
        return await self._changed(
            update(_CODES)
            .where(_CODES.c.id == code_id, _CODES.c.used_at.is_(None))
            .values(used_at=now)
        )

    # -- pre-auth tokens -----------------------------------------------------

    async def insert_preauth(self, row: PreauthRecord) -> None:
        await self._conn.execute(insert(_PREAUTH).values(_values(row)))

    async def preauth_by_hash(self, value: bytes) -> PreauthRecord | None:
        query = _columns(_PREAUTH, PreauthRecord).where(_PREAUTH.c.token_hash == value)
        row = await self._one(query)
        return None if row is None else PreauthRecord(**row)

    async def use_preauth(self, preauth_id: uuid.UUID, now: datetime) -> bool:
        return await self._changed(
            update(_PREAUTH)
            .where(_PREAUTH.c.id == preauth_id, _PREAUTH.c.used_at.is_(None))
            .values(used_at=now)
        )

    async def void_preauth(self, user_id: uuid.UUID, now: datetime) -> None:
        await self._conn.execute(
            update(_PREAUTH)
            .where(_PREAUTH.c.user_id == user_id, _PREAUTH.c.used_at.is_(None))
            .values(used_at=now)
        )

    # -- sessions ------------------------------------------------------------

    async def insert_session(self, row: SessionRecord) -> None:
        await self._conn.execute(insert(_SESSIONS).values(_values(row)))

    async def session_by_hash(self, value: bytes) -> SessionRecord | None:
        query = _columns(_SESSIONS, SessionRecord).where(_SESSIONS.c.token_hash == value)
        row = await self._one(query)
        return None if row is None else SessionRecord(**row)

    async def session_by_id(self, session_id: uuid.UUID) -> SessionRecord | None:
        query = _columns(_SESSIONS, SessionRecord).where(_SESSIONS.c.id == session_id)
        row = await self._one(query)
        return None if row is None else SessionRecord(**row)

    async def sessions_of(self, user_id: uuid.UUID) -> list[SessionRecord]:
        query = (
            _columns(_SESSIONS, SessionRecord)
            .where(_SESSIONS.c.user_id == user_id, _SESSIONS.c.revoked_at.is_(None))
            .order_by(_SESSIONS.c.created_at, _SESSIONS.c.id)
        )
        rows = (await self._conn.execute(query)).mappings().all()
        return [SessionRecord(**row) for row in rows]

    async def update_session(self, session_id: uuid.UUID, values: Mapping[str, object]) -> None:
        await self._conn.execute(
            update(_SESSIONS).where(_SESSIONS.c.id == session_id).values(dict(values))
        )

    async def rotate_session(self, session_id: uuid.UUID, old: bytes, new: bytes) -> bool:
        return await self._changed(
            update(_SESSIONS)
            .where(_SESSIONS.c.id == session_id, _SESSIONS.c.token_hash == old)
            .values(token_hash=new)
        )

    async def revoke_sessions(
        self, user_id: uuid.UUID, now: datetime, *, keep: uuid.UUID | None = None
    ) -> list[uuid.UUID]:
        statement = (
            update(_SESSIONS)
            .where(_SESSIONS.c.user_id == user_id, _SESSIONS.c.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        if keep is not None:
            statement = statement.where(_SESSIONS.c.id != keep)
        rows = await self._conn.execute(statement.returning(_SESSIONS.c.id))
        return [row[0] for row in rows]

    async def revoke_session(self, session_id: uuid.UUID, now: datetime) -> bool:
        return await self._changed(
            update(_SESSIONS)
            .where(_SESSIONS.c.id == session_id, _SESSIONS.c.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def consume_reauth(self, session_id: uuid.UUID, scope: str, now: datetime) -> bool:
        return await self._changed(
            update(_SESSIONS)
            .where(
                _SESSIONS.c.id == session_id,
                _SESSIONS.c.reauth_scope == scope,
                _SESSIONS.c.reauth_until > now,
            )
            .values(reauth_until=None, reauth_scope=None)
        )

    # -- throttle ------------------------------------------------------------

    async def locked_until(self, keys: Sequence[str]) -> datetime | None:
        result = await self._conn.execute(
            select(func.max(_THROTTLE.c.locked_until)).where(_THROTTLE.c.key.in_(list(keys)))
        )
        value = result.scalar()
        return value if isinstance(value, datetime) else None

    async def add_failure(self, key: str, now: datetime) -> int:
        statement = pg_insert(_THROTTLE).values(key=key, failures=1, updated_at=now)
        counted = statement.on_conflict_do_update(
            index_elements=[_THROTTLE.c.key],
            set_={"failures": _THROTTLE.c.failures + 1, "updated_at": now},
        ).returning(_THROTTLE.c.failures)
        return int((await self._conn.execute(counted)).scalar_one())

    async def set_lock(self, key: str, until: datetime) -> None:
        await self._conn.execute(
            update(_THROTTLE).where(_THROTTLE.c.key == key).values(locked_until=until)
        )

    async def clear_throttle(self, keys: Sequence[str]) -> None:
        await self._conn.execute(delete(_THROTTLE).where(_THROTTLE.c.key.in_(list(keys))))

    def audit(self, event: AuditEvent) -> None:
        self.events.append(event)


class SqlAuthStore:
    """One transaction per begin(); audit events are its last statements."""

    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[SqlAuthTx]:
        async with self._engine.begin() as conn:
            tx = SqlAuthTx(conn)
            yield tx
            await append_events(conn, self._clock, tx.events)
