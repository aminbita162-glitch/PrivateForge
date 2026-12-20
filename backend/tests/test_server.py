from __future__ import annotations

import pytest

from app.main import UVICORN_WORKERS, build_server_config


def test_exactly_one_worker_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    config = build_server_config()
    assert UVICORN_WORKERS == 1
    assert config.workers == 1


def test_server_hides_internals() -> None:
    config = build_server_config()
    assert config.access_log is False
    assert config.server_header is False
    assert config.date_header is False
    assert config.factory is True
