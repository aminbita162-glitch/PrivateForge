"""PostgreSQL advisory locks (Phase 4 D2).

- try_session_lock: session-level try-lock on a DEDICATED connection (the lock
  lives as long as the connection; the caller keeps it open for the critical
  section and closes it afterwards).
- audit_chain_lock: transaction-level lock serializing audit chain inserts
  (C4: pg_advisory_xact_lock(hashtext('pf_audit_chain'))); released at commit.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

#: Key of the audit chain serialization lock (C4).
AUDIT_CHAIN_LOCK: Final = "pf_audit_chain"
#: Key of the egress attestation chain lock (C7.1).
EGRESS_CHAIN_LOCK: Final = "pf_egress_chain"
#: Key of the single-migration lock (D3: only one pfctl migrate runs).
MIGRATION_LOCK: Final = "pf_migrate"


async def try_session_lock(conn: AsyncConnection, key: str) -> bool:
    """Try to take the session-level advisory lock `key` on this connection."""
    result = await conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": key})
    return bool(result.scalar())


async def session_unlock(conn: AsyncConnection, key: str) -> bool:
    """Release the session-level advisory lock `key` (False if not held)."""
    result = await conn.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": key})
    return bool(result.scalar())


async def audit_chain_lock(conn: AsyncConnection) -> None:
    """Take the transaction-level audit chain lock (held until commit/rollback)."""
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": AUDIT_CHAIN_LOCK}
    )


async def egress_chain_lock(conn: AsyncConnection) -> None:
    """Take the transaction-level egress chain lock (held until commit/rollback)."""
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": EGRESS_CHAIN_LOCK}
    )
