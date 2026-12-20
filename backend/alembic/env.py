"""Alembic environment (Phase 4 D1): migrations run as pf_owner over TLS
verify-full, exactly like app.db.engine builds the application engine.

The URL can be overridden via config.attributes["db_url"] (tests point the
migration cycle at a scratch database without touching PF_* settings).
"""

from __future__ import annotations

import asyncio
from typing import Any

from alembic import context
from sqlalchemy import URL, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.core.config import Settings
from app.db.engine import MIGRATION_USER, db_url_for
from app.db.models import metadata

config = context.config

target_metadata = metadata


def _db_url() -> URL:
    """The migration URL: tests may override it with a sqlalchemy URL object."""
    override: URL | None = config.attributes.get("db_url")
    if override is not None:
        return override
    return db_url_for(Settings(), user=MIGRATION_USER)


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a database connection."""
    context.configure(
        url=str(_db_url()),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=False,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=False,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """Run migrations against a live connection (async engine, pf_owner)."""
    connectable = async_engine_from_config(
        {"sqlalchemy.url": str(_db_url())},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
