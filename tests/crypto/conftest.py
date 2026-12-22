"""Integration tests against the compose postgres (Phase 5 D4).

Run by `scripts/net.sh db` inside the pinned python container attached to the
network net_data, against the scratch database PF_CRYPTO_TEST_DB (migrated by
`pfctl migrate` before the session starts). Keys are initialized by the tests
themselves with synthetic KEK material (R-069: synthetic data only); nothing
here touches the real `pf` database or its key registry.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.db.engine import create_db_engine, create_session_factory
from app.db.keystore import SqlKeyStore

Register = Callable[[str, dict[str, Any]], None]


def _require_env() -> None:
    missing = [name for name in ("PF_DB_HOST", "PF_CRYPTO_TEST_DB") if name not in os.environ]
    if missing:
        pytest.fail(f"tests/crypto needs {missing} set (run via scripts/net.sh db)")


@pytest.fixture
def db_settings() -> Settings:
    _require_env()
    return Settings(db_name=os.environ["PF_CRYPTO_TEST_DB"])


@pytest.fixture
def kek() -> bytes:
    return os.urandom(32)


@pytest_asyncio.fixture
async def engine(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    target = create_db_engine(db_settings)
    yield target
    await target.dispose()


@pytest_asyncio.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    factory = create_session_factory(engine)
    async with factory() as active:
        yield active


@pytest.fixture
def store(engine: AsyncEngine) -> SqlKeyStore:
    return SqlKeyStore(engine)


@pytest_asyncio.fixture
async def keys(store: SqlKeyStore, kek: bytes, engine: AsyncEngine) -> AsyncIterator[KeyService]:
    """A key service with this session's synthetic KEK in a clean registry.

    The key tables are wiped at teardown so every test initializes its own
    key set against the shared scratch database.
    """
    service = KeyService(store)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM conversation_keys"))
        await conn.execute(text("DELETE FROM key_registry"))


@pytest_asyncio.fixture
async def cleanup(engine: AsyncEngine) -> AsyncIterator[Register]:
    """Collect (sql, params) cleanups; run them newest-first at teardown."""
    statements: list[tuple[str, dict[str, Any]]] = []

    def register(sql: str, params: dict[str, Any]) -> None:
        statements.append((sql, params))

    yield register
    async with engine.begin() as conn:
        for sql, params in reversed(statements):
            await conn.execute(text(sql), params)
