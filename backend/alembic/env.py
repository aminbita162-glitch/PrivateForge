"""Alembic environment (Phase 4 D1): migrations run as pf_owner over TLS
verify-full, with the same engine hardening as the application (app.db.engine).

config.attributes["db_name"] may override the target database so tests can
point the migration cycle at a scratch database without touching PF_* settings.
"""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import URL
from sqlalchemy.engine import Connection

from app.core.config import Settings
from app.db.engine import MIGRATION_USER, create_migration_engine
from app.db.models import metadata

config = context.config

target_metadata = metadata


def _settings() -> Settings:
    """Migration settings; tests may override the target database name."""
    base = Settings()
    database = config.attributes.get("db_name")
    if database is not None:
        return base.model_copy(update={"db_name": str(database)})
    return base


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a database connection (no secrets needed)."""
    settings = _settings()
    context.configure(
        url=URL.create(
            drivername="postgresql+asyncpg",
            username=MIGRATION_USER,
            host=settings.db_host,
            port=settings.db_port,
            database=settings.db_name,
        ),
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
    connectable = create_migration_engine(_settings())
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
