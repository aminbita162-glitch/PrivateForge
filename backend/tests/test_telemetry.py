from __future__ import annotations

import importlib.util

import pytest
from fastapi import FastAPI

from app.main import create_app


def test_framework_telemetry_is_disabled(app: FastAPI) -> None:
    config = app._telemetry
    for flag in ("tracing", "metrics", "logs", "operation_spans", "auto_configure"):
        assert config[flag] is False
    assert app._native_telemetry.enabled() is False


def test_auto_configure_environment_variable_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    assert create_app()._telemetry["auto_configure"] is False


@pytest.mark.parametrize("module", ["opentelemetry.sdk", "opentelemetry.exporter"])
def test_no_telemetry_sdk_or_exporter_installed(module: str) -> None:
    assert importlib.util.find_spec(module.split(".", maxsplit=1)[0]) is not None
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:
        spec = None
    assert spec is None
