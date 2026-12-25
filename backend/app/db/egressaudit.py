"""egress_audit storage (C7.1): attested appends and verification.

Runs as pf_app, which may only SELECT and INSERT here (migration 0006). Appends take their own
advisory lock, so two sends never attest against the same predecessor.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Final

import structlog
from sqlalchemy import RowMapping, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Clock
from app.core.crypto.keys import UnknownKeyError
from app.core.crypto.registry import KIND_K_AUDIT, KeyService
from app.db.advisory import egress_chain_lock
from app.db.engine import snapshot
from app.db.models import metadata
from app.services.privacy.attestation import (
    CHAIN_EGRESS,
    AttestedFields,
    EgressEntry,
    EgressPage,
    EgressRecord,
    EgressReport,
    EgressVerifier,
    attest,
)

log = structlog.get_logger("app.egress")

_LOG: Final = metadata.tables["egress_audit"]
_CHECKPOINTS: Final = metadata.tables["audit_checkpoints"]
_NEXT_ID: Final = "SELECT nextval(pg_get_serial_sequence('egress_audit', 'id'))"
_BATCH: Final = 1000
_ENTRY: Final = tuple(name for name in EgressEntry.__dataclass_fields__ if name != "verified")


def _attested(row: RowMapping) -> AttestedFields:
    values = {name: row[name] for name in AttestedFields.__dataclass_fields__}
    values["sanitized_image_sha256"] = tuple(row["sanitized_image_sha256"] or ())
    return AttestedFields(**values)


async def _checkpoint(conn: AsyncConnection) -> bytes | None:
    query = (
        select(_CHECKPOINTS.c.chain_hash)
        .where(_CHECKPOINTS.c.chain == CHAIN_EGRESS)
        .order_by(_CHECKPOINTS.c.id.desc())
        .limit(1)
    )
    value = (await conn.execute(query)).scalar()
    return None if value is None else bytes(value)


async def _head(conn: AsyncConnection) -> bytes | None:
    """Attestation of the newest row, else of the latest checkpoint, else None."""
    query = select(_LOG.c.attestation).order_by(_LOG.c.id.desc()).limit(1)
    value = (await conn.execute(query)).scalar()
    return await _checkpoint(conn) if value is None else bytes(value)


class SqlEgressAudit:
    def __init__(self, engine: AsyncEngine, clock: Clock, keys: KeyService) -> None:
        self._engine = engine
        self._clock = clock
        self._keys = keys

    async def append(self, record: EgressRecord) -> None:
        key_id = self._keys.active_global(KIND_K_AUDIT)
        # Counted first: it writes through a connection of its own.
        await self._keys.count_use(key_id)
        async with self._engine.begin() as conn:
            await egress_chain_lock(conn)
            row = AttestedFields(
                id=int((await conn.execute(text(_NEXT_ID))).scalar_one()),
                ts=self._clock.now(),
                conversation_id=record.conversation_id,
                model_id=record.model_id,
                payload_sha256=record.payload_sha256,
                sanitized_image_sha256=record.sanitized_image_sha256,
                policy_version=record.policy_version,
                ruleset_hash=record.ruleset_hash,
                sensitivity=record.sensitivity,
            )
            values: dict[str, Any] = {
                name: getattr(row, name) for name in AttestedFields.__dataclass_fields__
            }
            values |= {
                "sanitized_image_sha256": list(record.sanitized_image_sha256),
                "provider": record.provider,
                "redaction_counts": dict(record.redaction_counts),
                "status": record.status.value,
                "attest_key_id": key_id,
                "attestation": attest(self._keys.ring.key(key_id), row, await _head(conn)),
            }
            await conn.execute(insert(_LOG).values(values))
        log.info("egress.recorded", status=record.status.value, provider=record.provider)

    def _key(self, key_id: int) -> bytes | None:
        try:
            return self._keys.ring.key(key_id)
        except UnknownKeyError:
            return None

    async def _rows(self, conn: AsyncConnection) -> AsyncIterator[RowMapping]:
        """All rows up to the newest one at the start of the call, in id order."""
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
            for row in rows:
                last = int(row["id"])
                yield row
            if len(rows) < _BATCH:
                return

    async def verify(self) -> EgressReport:
        return (await self.page(0)).report

    async def page(self, limit: int) -> EgressPage:
        """Verify the whole chain and keep the newest `limit` rows with their marks."""
        async with snapshot(self._engine) as conn:
            verifier = EgressVerifier(self._key, await _checkpoint(conn))
            kept: list[EgressEntry] = []
            async for row in self._rows(conn):
                fits = verifier.feed(_attested(row), row["attest_key_id"], row["attestation"])
                values = {name: row[name] for name in _ENTRY}
                verified = fits and row["conversation_id"] is not None
                kept.append(EgressEntry(**values, verified=verified))
                del kept[: max(0, len(kept) - limit)]
        return EgressPage(kept[::-1], verifier.report())
