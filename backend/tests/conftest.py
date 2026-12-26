"""Shared fixtures. Hypothesis is derandomized: no unseeded randomness (R-053)."""

from __future__ import annotations

import io
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import structlog
from fastapi import FastAPI
from hypothesis import HealthCheck, settings

from app.core.clock import FrozenClock
from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.main import create_app
from tests.core.crypto.fakes import MemoryKeyStore
from tests.http_client import AppClient

settings.register_profile(
    "pf",
    derandomize=True,
    deadline=None,
    database=None,
    print_blob=True,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
settings.load_profile("pf")


@pytest.fixture(autouse=True, scope="session")
def _fresh_logging() -> None:
    """Mutation runs start several sessions in one process; the output of the last one is closed."""
    structlog.reset_defaults()


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never depend on PF_* variables of the surrounding environment."""
    for key in list(os.environ):
        if key.upper().startswith("PF_"):
            monkeypatch.delenv(key)


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), monotonic_start=100.0)


@pytest.fixture
def log_stream() -> io.StringIO:
    return io.StringIO()


@pytest.fixture
def app(clock: FrozenClock, log_stream: io.StringIO) -> FastAPI:
    return create_app(settings=Settings(env="test"), clock=clock, log_stream=log_stream)


@pytest.fixture
def client(app: FastAPI) -> AppClient:
    return AppClient(app)


@pytest.fixture
async def unlocked_app(clock: FrozenClock, log_stream: io.StringIO) -> AsyncIterator[FastAPI]:
    """An app whose key manager is unlocked (Phase 5): data routes pass the gate."""
    store = MemoryKeyStore()
    application = create_app(
        settings=Settings(env="test"), clock=clock, log_stream=log_stream, key_store=store
    )
    keys = application.state.key_manager.keys
    assert isinstance(keys, KeyService)
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    yield application
    keys.lock()


@pytest.fixture
def unlocked_client(unlocked_app: FastAPI) -> AppClient:
    return AppClient(unlocked_app)


def log_records(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
