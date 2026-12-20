"""FastAPI application factory and the single-process server configuration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final, TextIO

import structlog
import uvicorn
from fastapi import FastAPI
from fastapi.telemetry import TelemetryConfig
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.v1.health import router as health_router
from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.db.engine import create_db_engine

log = structlog.get_logger("app.db")

# DEV-5 / ADR-026: authoritative in-memory state requires exactly one process.
UVICORN_WORKERS: Final = 1
# R-014 / P4: framework telemetry is switched off explicitly (no SDK or exporter
# is installed either); validation-failure telemetry would include submitted input.
TELEMETRY_OFF: Final[TelemetryConfig] = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


def _create_db_engine_or_none(settings: Settings) -> AsyncEngine | None:
    """Build the database engine; None (and a log event) when secrets are absent.

    A missing secret file or CA is an environment problem, not an app bug: the
    health endpoint reports db "down" (D4) and the process stays up so the
    operator can fix the environment; pfctl migrate/db-check fail loudly with
    the same cause. No file names or values are logged (R-063, R-013).
    """
    try:
        return create_db_engine(settings)
    except (FileNotFoundError, NotADirectoryError):
        log.warning("db.engine_unavailable", reason="SECRET_FILE_MISSING")
        return None


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    log_stream: TextIO | None = None,
) -> FastAPI:
    """Build the application. Unsafe settings raise before anything starts."""
    resolved_settings = settings or Settings()
    resolved_clock = clock or SystemClock()
    configure_logging(stream=log_stream, clock=resolved_clock)
    db_engine = _create_db_engine_or_none(resolved_settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if app.state.db_engine is not None:
                await app.state.db_engine.dispose()

    app = FastAPI(
        title="PrivateForge",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        debug=False,
        telemetry=TELEMETRY_OFF,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.db_engine = db_engine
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
