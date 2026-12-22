"""GET /api/v1/health: liveness, database status and key state (Phase 4 D4, Phase 5 D2).

Reports {"status": "ok", "db": "ok"|"down", "keys": "locked"|"unlocked"} and
no internals: no error detail, no reason, no timings (R-063, P7).
A failed database probe is not a crash:
the process is alive, data endpoints fail-closed on their own paths (P1).
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from fastapi import APIRouter, Request

from app.api.v1 import API_PREFIX
from app.core.crypto.unlock import KeyManager

router = APIRouter(prefix=API_PREFIX)


class ProbeConnection(Protocol):
    """The part of an async connection the probe uses."""

    async def exec_driver_sql(self, statement: str) -> object: ...


class ProbeEngine(Protocol):
    """The part of an async engine the probe uses."""

    def connect(self) -> AbstractAsyncContextManager[ProbeConnection]: ...


async def db_probe(engine: ProbeEngine | None) -> str:
    """Probe the database with SELECT 1; any failure means "down" (P1)."""
    if engine is None:
        return "down"
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1")
    except Exception:  # noqa: BLE001 - fail-closed: every probe failure is "down"
        return "down"
    return "ok"


@router.get("/health")
async def health(request: Request) -> dict[str, str]:
    engine = getattr(request.app.state, "db_engine", None)
    manager = getattr(request.app.state, "key_manager", None)
    keys = manager.state if isinstance(manager, KeyManager) else "locked"
    return {"status": "ok", "db": await db_probe(engine), "keys": keys}
