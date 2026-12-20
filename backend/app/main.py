"""FastAPI application factory and the single-process server configuration."""

from __future__ import annotations

from typing import Final, TextIO

import uvicorn
from fastapi import FastAPI
from fastapi.telemetry import TelemetryConfig

from app.api.v1.health import router as health_router
from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware

# DEV-5 / ADR-026: authoritative in-memory state requires exactly one process.
UVICORN_WORKERS: Final = 1
# R-014 / P4: framework telemetry is switched off explicitly (no SDK or exporter is
# installed either); validation-failure telemetry would include submitted input.
TELEMETRY_OFF: Final[TelemetryConfig] = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    log_stream: TextIO | None = None,
) -> FastAPI:
    """Build the application. Unsafe settings raise before anything starts."""
    resolved_settings = settings or Settings()
    resolved_clock = clock or SystemClock()
    configure_logging(stream=log_stream, clock=resolved_clock)

    app = FastAPI(
        title="PrivateForge",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        debug=False,
        telemetry=TELEMETRY_OFF,
    )
    app.state.settings = resolved_settings
    install_error_handlers(app)
    app.include_router(health_router)
    app.add_middleware(RequestContextMiddleware, clock=resolved_clock)
    return app


def build_server_config(host: str = "127.0.0.1", port: int = 8000) -> uvicorn.Config:
    """uvicorn configuration: one worker, no access log, no server header."""
    return uvicorn.Config(
        "app.main:create_app",
        factory=True,
        host=host,
        port=port,
        workers=UVICORN_WORKERS,
        access_log=False,
        server_header=False,
        date_header=False,
        proxy_headers=False,
        log_config=None,
    )
