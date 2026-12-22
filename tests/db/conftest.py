"""Integration tests against the compose postgres (Phase 4 D5).

Run by `scripts/net.sh db` inside the pinned python container attached to the
compose network net_data, with TLS verify-full: PF_DB_* selects the pf
database (already migrated by `pfctl migrate`), PF_TEST_MIGRATION_DB selects
a scratch database for the migration cycle test. Every test creates only its
own rows under unique marker values and cleans them up as pf_owner; tests
never share state (R-053).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.cli.main import alembic_config
from app.core.config import Settings
from app.core.crypto import aead
from app.core.crypto.aead import KEY_BYTES
from app.core.crypto.columns import Sealed
from app.db.engine import MIGRATION_USER, create_db_engine, create_session_factory
from app.db.models import User
from app.db.tx import transaction
from app.db.uuid7 import new_id

Cleanup = Callable[[str, dict[str, Any]], None]


def _require_env() -> None:
    missing = [name for name in ("PF_DB_HOST", "PF_TEST_MIGRATION_DB") if name not in os.environ]
    if missing:
        pytest.fail(f"tests/db needs {missing} set (run via scripts/net.sh db)")


@pytest.fixture
def db_settings() -> Settings:
    _require_env()
    return Settings()


@pytest.fixture
def scratch_db(db_settings: Settings) -> str:
    _require_env()
    return os.environ["PF_TEST_MIGRATION_DB"]


def alembic_for(settings: Settings, database: str) -> Config:
    """Alembic Config pointing the migrations at `database` (default: pf)."""
    config = alembic_config()
    config.attributes["db_name"] = database
    return config


@pytest_asyncio.fixture
async def owner_engine(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_db_engine(db_settings, user=MIGRATION_USER)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def app_engine(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_db_engine(db_settings)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def owner_session(owner_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with create_session_factory(owner_engine)() as session:
        yield session


@pytest_asyncio.fixture
async def app_session(app_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with create_session_factory(app_engine)() as session:
        yield session


@pytest_asyncio.fixture
async def cleanup(owner_engine: AsyncEngine) -> AsyncIterator[Cleanup]:
    """Register (sql, params) while building rows; run in reverse as pf_owner."""
    statements: list[tuple[str, dict[str, Any]]] = []

    def register(sql: str, params: dict[str, Any]) -> None:
        statements.append((sql, params))

    yield register
    async with owner_engine.connect() as conn:
        for sql, params in reversed(statements):
            await conn.execute(text(sql), params)
        await conn.commit()


def sealed_content(
    row_id: uuid.UUID, *, table: str = "messages", column: str = "content_enc"
) -> Sealed:
    """A C3-format ciphertext with a synthetic key (R-013, R-069).

    Phase 5 made every *_enc column a SealedColumn: raw bytes are refused at
    bind time, so schema tests insert a valid-format, wrong-value ciphertext.
    """
    return Sealed(
        aead.encrypt(
            b"s" * KEY_BYTES,
            kek_id=1,
            dek_id=1,
            location=aead.Location(table=table, column=column, row_id=row_id),
            plaintext=b"synthetic",
        )
    )


class UserRow:
    """Marker values of one synthetic user (R-069: synthetic data only)."""

    def __init__(self, marker: str, email: str, user_id: uuid.UUID) -> None:
        self.marker = marker
        self.email = email
        self.id: uuid.UUID = user_id


@pytest_asyncio.fixture
async def make_user(app_session: AsyncSession, cleanup: Cleanup) -> AsyncIterator[UserRow]:
    """Create one synthetic user (with cascade-safe cleanup) and yield it.

    Cleanup runs in reverse registration order, so the user delete is
    registered first and executed last: conversation-less files, then
    conversations (cascading to messages/chunks/keys/pseudonyms), then the
    user itself.
    """
    marker = new_id().hex
    email = f"u{marker}@test.invalid"
    user = User(id=new_id(), email=email, password_hash="x" * 32, role="user")
    async with transaction(app_session):
        app_session.add(user)
    cleanup("DELETE FROM users WHERE email = :email", {"email": email})
    cleanup(
        "DELETE FROM conversations WHERE user_id IN (SELECT id FROM users WHERE email = :email)",
        {"email": email},
    )
    cleanup(
        "DELETE FROM files WHERE conversation_id IS NULL AND user_id IN"
        " (SELECT id FROM users WHERE email = :email)",
        {"email": email},
    )
    yield UserRow(marker=marker, email=email, user_id=user.id)
