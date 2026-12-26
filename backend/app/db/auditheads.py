"""Newest rows of both audit chains, and the rows of an external digest (Phase 16 D6)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Clock
from app.db.engine import snapshot
from app.db.models import metadata
from app.services.audit import CHAIN_AUDIT_LOG
from app.services.heads import Head, Heads, Stored
from app.services.privacy.attestation import CHAIN_EGRESS

_CHECKPOINTS: Final = metadata.tables["audit_checkpoints"]
_HASH: Final[Mapping[str, ColumnElement[Any]]] = {
    CHAIN_AUDIT_LOG: metadata.tables[CHAIN_AUDIT_LOG].c.row_hash,
    CHAIN_EGRESS: metadata.tables[CHAIN_EGRESS].c.attestation,
}
_BATCH: Final = 1000


class SqlHeads:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    async def _head(self, conn: AsyncConnection, chain: str) -> Head | None:
        table, value = metadata.tables[chain], _HASH[chain]
        query = (
            select(table.c.id, value, table.c.ts)
            .where(value.is_not(None))
            .order_by(table.c.id.desc())
            .limit(1)
        )
        row = (await conn.execute(query)).first()
        return None if row is None else Head(id=row[0], hash=bytes(row[1]).hex(), ts=row[2])

    async def heads(self) -> Heads:
        async with snapshot(self._engine) as conn:
            return Heads(
                at=self._clock.now(),
                audit_log=await self._head(conn, CHAIN_AUDIT_LOG),
                egress_audit=await self._head(conn, CHAIN_EGRESS),
            )

    async def stored(self, chain: str, ids: Sequence[int]) -> Stored:
        table, value = metadata.tables[chain], _HASH[chain]
        hashes: dict[int, bytes | None] = {}
        async with snapshot(self._engine) as conn:
            for start in range(0, len(ids), _BATCH):
                query = select(table.c.id, value).where(table.c.id.in_(ids[start : start + _BATCH]))
                for row_id, digest in (await conn.execute(query)).all():
                    hashes[int(row_id)] = None if digest is None else bytes(digest)
            last = select(func.max(_CHECKPOINTS.c.last_deleted_id)).where(
                _CHECKPOINTS.c.chain == chain
            )
            removed = (await conn.execute(last)).scalar()
        return Stored(hashes, int(removed or 0))
