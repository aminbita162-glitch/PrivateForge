"""pfctl db-check against the migrated database (Phase 4 D3/D5)."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli.main import collect_problems
from app.db import advisory


async def test_db_check_finds_no_problems(owner_engine: AsyncEngine) -> None:
    """Extensions, roles, grants and schema all match the model on the pf DB."""
    assert await collect_problems(owner_engine) == []


async def test_db_check_detects_a_missing_grant(owner_engine: AsyncEngine) -> None:
    """Non-vacuity (R-020): a revoked privilege makes db-check fail, and the
    re-grant restores the healthy state."""
    async with owner_engine.connect() as conn:
        await conn.execute(text("REVOKE DELETE ON users FROM pf_app"))
        await conn.commit()
    try:
        problems = await collect_problems(owner_engine)
        assert any("DELETE" in problem and "users" in problem for problem in problems)
    finally:
        async with owner_engine.connect() as conn:
            await conn.execute(text("GRANT DELETE ON users TO pf_app"))
            await conn.commit()
    assert await collect_problems(owner_engine) == []


async def test_migration_lock_is_exclusive(owner_engine: AsyncEngine) -> None:
    """The pf_migrate advisory lock is held per connection (second taker fails)."""
    async with owner_engine.connect() as conn:
        assert await advisory.try_session_lock(conn, advisory.MIGRATION_LOCK)
        try:
            async with owner_engine.connect() as other:
                assert not await advisory.try_session_lock(other, advisory.MIGRATION_LOCK)
        finally:
            assert await advisory.session_unlock(conn, advisory.MIGRATION_LOCK)
