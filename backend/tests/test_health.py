"""GET /api/v1/health: liveness plus database status (Phase 4 D4)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import NoReturn

from app.api.v1.health import db_probe
from app.core.clock import FrozenClock
from app.core.config import Settings
from app.main import create_app
from tests.http_client import AppClient


def test_health_reports_db_down_without_secret_file(client: AppClient) -> None:
    """No database secret file in the test environment => engine None => down."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "down", "keys": "locked"}


def test_health_reports_db_down_when_ca_is_missing(
    clock: FrozenClock, log_stream: io.StringIO, tmp_path: Path
) -> None:
    """An existing password file but a missing CA still means down, no details."""
    password_file = tmp_path / "db_password"
    password_file.write_text("synthetic", encoding="utf-8")
    settings = Settings(env="test", db_password_file=password_file)
    app = create_app(settings=settings, clock=clock, log_stream=log_stream)
    response = AppClient(app).get("/api/v1/health")
    assert response.json() == {"status": "ok", "db": "down", "keys": "locked"}


async def test_db_probe_is_down_for_a_failing_engine() -> None:
    """A failing probe is reported as down with no error details (D4, P1)."""

    class _FailingEngine:
        def connect(self) -> NoReturn:
            msg = "connection refused"
            raise OSError(msg)

    assert await db_probe(None) == "down"
    assert await db_probe(_FailingEngine()) == "down"


def test_health_exposes_no_server_internals(client: AppClient) -> None:
    response = client.get("/api/v1/health")
    assert "server" not in response.headers
    assert "x-powered-by" not in response.headers


def test_interactive_docs_and_openapi_are_not_served(
    client: AppClient, unlocked_client: AppClient
) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    # while LOCKED the gate answers 423 before routing; unlocked it must be 404
    assert client.get("/api/v1/openapi.json").status_code == 423
    assert unlocked_client.get("/api/v1/openapi.json").status_code == 404


def test_health_reports_key_state(unlocked_client: AppClient) -> None:
    """While unlocked the health endpoint says so; never a reason or detail."""
    response = unlocked_client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "down", "keys": "unlocked"}
