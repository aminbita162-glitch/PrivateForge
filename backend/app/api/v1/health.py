"""GET /api/v1/health: liveness plus database status only (Phase 4 D4).

Reports {"status": "ok", "db": "ok"|"down"} and no internals: no error detail,
no reason, no timings (R-063, P7). A failed database probe is not a crash:
the process is alive, data endpoints fail-closed on their own paths.
"""

from __future__ import annotations

import asyncpg
from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1 import API_PREFIX

router = APIRouter(prefix=API_PREFIX)


async def db_status(request: Request) -> str:
    """Probe the database with SELECT 1; anything wrong is reported as "down"."""
    engine = getattr(request.app.state, "db_engine", None)
    if engine is None:
        return "down"
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1")
    except (OSError, SQLAlchemyError, asyncpg.PostgresError, ValueError):
        return "down"
    return "ok"


@router.get("/health")
async def health(request: Request) -> dict[str, str]:
    return {"status": "ok", "db": await db_status(request)}
