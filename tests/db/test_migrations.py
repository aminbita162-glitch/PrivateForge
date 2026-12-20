"""G32: migration cycle on a scratch database and empty autogenerate diff."""

from __future__ import annotations

import asyncio

from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.db.drift import schema_drift
from app.db.engine import MIGRATION_USER, create_db_engine
from conftest import alembic_for


def test_upgrade_downgrade_upgrade_on_fresh_database(
    db_settings: Settings, scratch_db: str
) -> None:
    """The full cycle works on the scratch database and ends at head with seeds."""
    config = alembic_for(db_settings, scratch_db)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")

    async def seeds() -> list[tuple[str, str, bool]]:
        engine = create_db_engine(
            db_settings.model_copy(update={"db_name": scratch_db}), user=MIGRATION_USER
        )
        try:
            async with engine.connect() as conn:
                rows = await conn.execute(
                    text(
                        "SELECT display_name, provider, is_enabled"
                        " FROM model_profiles ORDER BY display_name"
                    )
                )
                return [(str(r[0]), str(r[1]), bool(r[2])) for r in rows]
        finally:
            await engine.dispose()

    assert asyncio.run(seeds()) == [
        ("Fast", "openai", False),
        ("Local", "local", False),
        ("Reasoning", "openai", False),
        ("Standard", "openai", False),
    ]


async def test_schema_drift_is_empty(app_engine: AsyncEngine) -> None:
    """G32: autogenerate sees no difference between the pf database and models."""
    assert await schema_drift(app_engine) == []


async def test_no_drift_after_full_cycle(db_settings: Settings, scratch_db: str) -> None:
    """The scratch database, cycled to head, also matches the models (G32)."""
    command.upgrade(alembic_for(db_settings, scratch_db), "head")
    engine = create_db_engine(
        db_settings.model_copy(update={"db_name": scratch_db}), user=MIGRATION_USER
    )
    try:
        assert await schema_drift(engine) == []
    finally:
        await engine.dispose()
