"""Deletion of old rows (C2 retention list, DEV-9, Phase 15 D5).

SqlRetention runs as pf_owner through `pfctl retention run`: the application role has no DELETE on
the audit tables. A chain loses only its oldest rows in one piece, and the checkpoint that lets
the verification start at the next row is written in the same transaction before they go.

SqlCleaner runs as pf_app in the worker for rows that only help to resume or repeat a request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import ColumnElement, Table, delete, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Clock
from app.db.advisory import audit_chain_lock, egress_chain_lock
from app.db.auditlog import append_events
from app.db.models import metadata
from app.services.audit import CHAIN_AUDIT_LOG, Action, AuditEvent
from app.services.chat.states import TERMINAL
from app.services.privacy.attestation import CHAIN_EGRESS

EGRESS_AGE: Final = timedelta(days=90)
AUDIT_AGE: Final = timedelta(days=400)
USAGE_MONTHS: Final = 24
#: After the end of the session, whatever ended it.
SESSION_AGE: Final = timedelta(days=7)
#: After the end of the answer; until then a client can resume it event by event.
CHUNK_AGE: Final = timedelta(hours=1)

_EGRESS: Final = metadata.tables["egress_audit"]
_AUDIT: Final = metadata.tables["audit_log"]
_CHECKPOINTS: Final = metadata.tables["audit_checkpoints"]
_USAGE: Final = metadata.tables["usage_ledger"]
_SESSIONS: Final = metadata.tables["sessions"]
_MESSAGES: Final = metadata.tables["messages"]
_CHUNKS: Final = metadata.tables["message_chunks"]
_IDEMPOTENCY: Final = metadata.tables["idempotency_keys"]
_MONTHS: Final = 12


def months_before(moment: datetime, months: int) -> datetime:
    """The first moment of the month that lies `months` before."""
    index = moment.year * _MONTHS + moment.month - 1 - months
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.replace(year=index // _MONTHS, month=index % _MONTHS + 1)


@dataclass(frozen=True)
class _Chain:
    name: str
    table: Table
    link: str
    age: timedelta


_CHAINS: Final = (
    _Chain(CHAIN_EGRESS, _EGRESS, "attestation", EGRESS_AGE),
    _Chain(CHAIN_AUDIT_LOG, _AUDIT, "row_hash", AUDIT_AGE),
)


class SqlRetention:
    def __init__(self, owner: AsyncEngine, clock: Clock) -> None:
        self._engine = owner
        self._clock = clock

    async def run(self, *, dry_run: bool) -> dict[str, int]:
        """Rows that were deleted, or would be, by table; everything or nothing."""
        now = self._clock.now()
        async with self._engine.begin() as conn:
            await conn.execute(text("SET LOCAL statement_timeout = '300s'"))
            await egress_chain_lock(conn)
            await audit_chain_lock(conn)
            counts = {
                chain.name: await self._shorten(conn, chain, now, dry_run=dry_run)
                for chain in _CHAINS
            }
            ended = func.least(
                _SESSIONS.c.abs_expires_at, _SESSIONS.c.idle_expires_at, _SESSIONS.c.revoked_at
            )
            for table, old in (
                (_USAGE, _USAGE.c.ts < months_before(now, USAGE_MONTHS)),
                (_SESSIONS, ended < now - SESSION_AGE),
            ):
                counts[table.name] = await _remove(conn, table, old, dry_run=dry_run)
            if not dry_run and any(counts.values()):
                target = ",".join(f"{name}:{count}" for name, count in counts.items())
                event = AuditEvent(Action.RETENTION_APPLIED, target=target)
                await append_events(conn, self._clock, [event])
        return counts

    @staticmethod
    async def _shorten(
        conn: AsyncConnection, chain: _Chain, now: datetime, *, dry_run: bool
    ) -> int:
        """Remove the rows before the first one that is young enough."""
        table = chain.table
        young = select(func.min(table.c.id)).where(table.c.ts >= now - chain.age)
        first = (await conn.execute(young)).scalar()
        newest = select(table.c.id, table.c[chain.link]).order_by(table.c.id.desc()).limit(1)
        if first is not None:
            newest = newest.where(table.c.id < first)
        last = (await conn.execute(newest)).first()
        if last is None:
            return 0
        if not dry_run:
            values = {
                "chain": chain.name,
                "last_deleted_id": int(last[0]),
                "chain_hash": bytes(last[1]),
                "ts": now,
            }
            await conn.execute(insert(_CHECKPOINTS).values(values))
        return await _remove(conn, table, table.c.id <= int(last[0]), dry_run=dry_run)


async def _remove(
    conn: AsyncConnection, table: Table, old: ColumnElement[bool], *, dry_run: bool
) -> int:
    if dry_run:
        query = select(func.count()).select_from(table).where(old)
        return int((await conn.execute(query)).scalar_one())
    return (await conn.execute(delete(table).where(old))).rowcount


class SqlCleaner:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def clean(self, now: datetime) -> Mapping[str, int]:
        finished = select(_MESSAGES.c.id).where(
            _MESSAGES.c.status.in_([status.value for status in TERMINAL]),
            _MESSAGES.c.completed_at < now - CHUNK_AGE,
        )
        async with self._engine.begin() as conn:
            chunks = await conn.execute(delete(_CHUNKS).where(_CHUNKS.c.message_id.in_(finished)))
            keys = await conn.execute(delete(_IDEMPOTENCY).where(_IDEMPOTENCY.c.expires_at < now))
        return {_CHUNKS.name: chunks.rowcount, _IDEMPOTENCY.name: keys.rowcount}
