"""audit_log storage (C4, Phase 6 D2): serialized appends and chain verification.

Runs as pf_app, which may only SELECT and INSERT here (migration 0006). Appends take
pg_advisory_xact_lock(hashtext('pf_audit_chain')) as the last lock of their transaction,
so callers write their own rows first and append afterwards.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

import structlog
from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Clock
from app.db.advisory import audit_chain_lock
from app.db.engine import snapshot
from app.db.models import metadata
from app.services.audit import (
    CHAIN_AUDIT_LOG,
    AuditEvent,
    AuditRow,
    ChainReport,
    ChainVerifier,
    row_hash,
)

log = structlog.get_logger("app.audit")

_LOG: Final = metadata.tables["audit_log"]
_CHECKPOINTS: Final = metadata.tables["audit_checkpoints"]
_NEXT_ID: Final = "SELECT nextval(pg_get_serial_sequence('audit_log', 'id'))"
#: Rows read per round trip during verification.
_BATCH: Final = 1000


async def _checkpoint(conn: AsyncConnection) -> tuple[int, bytes] | None:
    query = (
        select(_CHECKPOINTS.c.last_deleted_id, _CHECKPOINTS.c.chain_hash)
        .where(_CHECKPOINTS.c.chain == CHAIN_AUDIT_LOG)
        .order_by(_CHECKPOINTS.c.id.desc())
        .limit(1)
    )
    row = (await conn.execute(query)).first()
    return None if row is None else (int(row[0]), bytes(row[1]))


async def _head(conn: AsyncConnection) -> bytes | None:
    """row_hash of the newest row, else of the latest checkpoint, else None."""
    newest = await conn.execute(select(_LOG.c.row_hash).order_by(_LOG.c.id.desc()).limit(1))
    value = newest.scalar()
    if value is not None:
        return bytes(value)
    checkpoint = await _checkpoint(conn)
    return None if checkpoint is None else checkpoint[1]


async def append_events(conn: AsyncConnection, clock: Clock, events: Sequence[AuditEvent]) -> None:
    """Append events inside the caller's transaction (the lock is held until it ends)."""
    if not events:
        return
    await audit_chain_lock(conn)
    prev = await _head(conn)
    for event in events:
        row = AuditRow(
            id=int((await conn.execute(text(_NEXT_ID))).scalar_one()),
            ts=clock.now(),
            actor=event.actor,
            action=event.action.value,
            target=event.target,
            ip_hash=event.ip_hash,
            prev_hash=prev,
        )
        prev = row_hash(row)
        values: dict[str, Any] = {
            "id": row.id,
            "ts": row.ts,
            "actor": row.actor,
            "action": row.action,
            "target": row.target,
            "ip_hash": row.ip_hash,
            "prev_hash": row.prev_hash,
            "row_hash": prev,
        }
        await conn.execute(insert(_LOG).values(values))


class SqlAuditLog:
    """Audit service on the live database."""

    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    async def append(self, event: AuditEvent) -> None:
        async with self._engine.begin() as conn:
            await append_events(conn, self._clock, [event])
        log.info("audit.appended", action=event.action.value)

    async def verify(self) -> ChainReport:
        """Verify the chain up to the newest row at the start of the call."""
        async with snapshot(self._engine) as conn:
            verifier = ChainVerifier(await _checkpoint(conn))
            newest = (await conn.execute(select(func.max(_LOG.c.id)))).scalar()
            last = -1
            while newest is not None:
                query = (
                    select(_LOG)
                    .where(_LOG.c.id > last, _LOG.c.id <= newest)
                    .order_by(_LOG.c.id)
                    .limit(_BATCH)
                )
                rows = (await conn.execute(query)).mappings().all()
                for item in rows:
                    last = int(item["id"])
                    row = AuditRow(**{key: item[key] for key in AuditRow.__dataclass_fields__})
                    if not verifier.feed(row, item["row_hash"]):
                        return verifier.report()
                if len(rows) < _BATCH:
                    break
        return verifier.report()
