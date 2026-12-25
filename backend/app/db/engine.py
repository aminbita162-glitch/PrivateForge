"""Async database engine and session (Phase 4 D2).

Connection rules (C2, D2): small fixed pool, pool_pre_ping, statement timeout,
TLS verify-full against the internal CA. Migrations connect as pf_owner
(MIGRATION_USER); the application connects as pf_app.
"""

from __future__ import annotations

import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool, Pool

from app.core.config import Settings

#: The role that owns the schema and runs migrations (C2).
MIGRATION_USER: Final = "pf_owner"
#: "pool size small" (D2): a fixed pool, no overflow bursts.
POOL_SIZE: Final[int] = 5
#: Fail fast when the database is unreachable (health must stay responsive).
CONNECT_TIMEOUT_S: Final[float] = 2.0


def read_password(password_file: Path) -> str:
    """Read the database password from its secret file (never logged, R-013)."""
    return password_file.read_text(encoding="utf-8").strip()


def db_url_for(settings: Settings, *, user: str) -> URL:
    """Async URL for the given role; the password is embedded (URL-escaped)."""
    return URL.create(
        drivername="postgresql+asyncpg",
        username=user,
        password=read_password(settings.db_password_file),
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
    )


def ssl_context(ca_file: Path) -> ssl.SSLContext:
    """TLS context with certificate and hostname verification (verify-full)."""
    context = ssl.create_default_context(cafile=str(ca_file))
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    return context


def create_db_engine(
    settings: Settings, *, user: str | None = None, poolclass: type[Pool] | None = None
) -> AsyncEngine:
    """Async engine for the given role with the D2 hardening options.

    A custom poolclass (migrations use NullPool) replaces the sized pool.
    """
    options: dict[str, object] = {
        "pool_pre_ping": True,
        "connect_args": {
            "ssl": ssl_context(settings.db_ca_file),
            "timeout": CONNECT_TIMEOUT_S,
            "server_settings": {"statement_timeout": str(settings.db_statement_timeout_ms)},
        },
    }
    if poolclass is None:
        options["pool_size"] = POOL_SIZE
        options["max_overflow"] = 0
    else:
        options["poolclass"] = poolclass
    return create_async_engine(db_url_for(settings, user=user or settings.db_user), **options)


@asynccontextmanager
async def snapshot(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """A connection whose queries all see the same moment.

    The verification of a chain reads its checkpoint first and its rows afterwards; without this
    the retention could remove rows in between, and an intact chain would look broken.
    """
    async with engine.connect() as conn:
        yield await conn.execution_options(isolation_level="REPEATABLE READ")


def create_migration_engine(settings: Settings, *, database: str | None = None) -> AsyncEngine:
    """Engine for migrations as pf_owner (NullPool: one connection at a time)."""
    effective = settings if database is None else settings.model_copy(update={"db_name": database})
    return create_db_engine(effective, user=MIGRATION_USER, poolclass=NullPool)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Session factory bound to the engine."""
    return async_sessionmaker(engine, expire_on_commit=False)
