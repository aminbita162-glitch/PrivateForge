"""pending_operations on PostgreSQL (C2, ADR-017), and the global purge."""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Clock
from app.db.auditlog import append_events
from app.db.models import metadata
from app.services.audit import Action, AuditEvent
from app.services.operations.model import OPEN, OperationRecord, State

_OPERATIONS: Final = metadata.tables["pending_operations"]
_USERS: Final = metadata.tables["users"]
_CONVERSATIONS: Final = metadata.tables["conversations"]
_FIELDS: Final = tuple(OperationRecord.__dataclass_fields__)
_ROWS: Final = select(*(_OPERATIONS.c[name] for name in _FIELDS))
#: Everything a user has written or uploaded, in an order that the foreign keys allow.
_CONTENT: Final = ("conversations", "files", "documents", "projects", "memory_items")
_PURGE_TIMEOUT: Final = "SET LOCAL statement_timeout = '300s'"
_ONE_AT_A_TIME: Final = "SELECT pg_advisory_xact_lock(hashtext('pf_operations'))"


class SqlOperationStore:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    async def owner(self) -> uuid.UUID | None:
        query = select(_USERS.c.id).where(_USERS.c.role == "owner").limit(1)
        async with self._engine.connect() as conn:
            return (await conn.execute(query)).scalar_one_or_none()

    async def insert(self, row: OperationRecord, event: AuditEvent) -> bool:
        states = [state.value for state in OPEN]
        taken = select(_OPERATIONS.c.id).where(
            _OPERATIONS.c.kind == row.kind, _OPERATIONS.c.state.in_(states)
        )
        async with self._engine.begin() as conn:
            await conn.execute(text(_ONE_AT_A_TIME))
            if (await conn.execute(taken)).first() is not None:
                return False
            values = {name: getattr(row, name) for name in _FIELDS}
            await conn.execute(insert(_OPERATIONS).values(values))
            await append_events(conn, self._clock, [event])
        return True

    async def operation(self, operation_id: uuid.UUID) -> OperationRecord | None:
        async with self._engine.connect() as conn:
            query = _ROWS.where(_OPERATIONS.c.id == operation_id)
            row = (await conn.execute(query)).mappings().first()
        return None if row is None else OperationRecord(**row)

    async def operations(self, limit: int) -> list[OperationRecord]:
        query = _ROWS.order_by(_OPERATIONS.c.requested_at.desc(), _OPERATIONS.c.id.desc())
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query.limit(limit))).mappings().all()
        return [OperationRecord(**row) for row in rows]

    async def move(
        self,
        operation_id: uuid.UUID,
        old: State,
        new: State,
        event: AuditEvent,
        signature: bytes | None = None,
    ) -> bool:
        values: dict[str, object] = {"state": new.value}
        if signature is not None:
            values["signature"] = signature
        change = (
            update(_OPERATIONS)
            .where(_OPERATIONS.c.id == operation_id, _OPERATIONS.c.state == old.value)
            .values(values)
        )
        async with self._engine.begin() as conn:
            if (await conn.execute(change)).rowcount != 1:
                return False
            await append_events(conn, self._clock, [event])
        return True

    # -- global purge ----------------------------------------------------------

    async def conversation_ids(self, user_id: uuid.UUID) -> list[uuid.UUID]:
        """Also those that are only marked as deleted."""
        query = select(_CONVERSATIONS.c.id).where(_CONVERSATIONS.c.user_id == user_id)
        async with self._engine.connect() as conn:
            return list((await conn.execute(query)).scalars())

    async def purge_content(self, user_id: uuid.UUID, actor: uuid.UUID | None) -> dict[str, int]:
        """Rows removed by table, all in one transaction; keys and chunks go by cascade."""
        async with self._engine.begin() as conn:
            await conn.execute(text(_PURGE_TIMEOUT))
            counts = {name: await _wipe(conn, name, user_id) for name in _CONTENT}
            event = AuditEvent(Action.CONTENT_PURGED, actor=actor, target=str(user_id))
            await append_events(conn, self._clock, [event])
        return counts


async def _wipe(conn: AsyncConnection, name: str, user_id: uuid.UUID) -> int:
    table = metadata.tables[name]
    return (await conn.execute(delete(table).where(table.c.user_id == user_id))).rowcount
