"""A dependency that is gone answers 503, a full volume 507, a bug 500 (CH-2, CH-3)."""

from __future__ import annotations

import errno
import io
import socket

import pytest
from fastapi import FastAPI
from sqlalchemy.exc import DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.core.errors import RETRY_AFTER_S, environment_status
from tests.http_client import AppClient

DETAIL = "PFCANARY-host-name"
CAUSE = Exception(DETAIL)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (OperationalError("SELECT 1", {}, CAUSE), 503),
        (InterfaceError("SELECT 1", {}, CAUSE), 503),
        (DBAPIError("SELECT 1", {}, CAUSE, connection_invalidated=True), 503),
        (PoolTimeoutError(DETAIL), 503),
        (ConnectionRefusedError(errno.ECONNREFUSED, DETAIL), 503),
        (socket.gaierror(socket.EAI_NONAME, DETAIL), 503),
        (TimeoutError(DETAIL), 503),
        (OSError(errno.EHOSTUNREACH, DETAIL), 503),
        (OSError(errno.ENOSPC, DETAIL), 507),
        (OSError(errno.EDQUOT, DETAIL), 507),
        (OSError(errno.EACCES, DETAIL), None),
        (DBAPIError("SELECT 1", {}, CAUSE), None),
        (IntegrityError("INSERT", {}, CAUSE), None),
        (ValueError(DETAIL), None),
    ],
)
def test_status_and_answer(
    app: FastAPI, log_stream: io.StringIO, error: Exception, status: int | None
) -> None:
    assert environment_status(error) == status

    @app.get("/broken")
    async def broken() -> None:
        raise error

    reply = AppClient(app).get("/broken")
    codes = {503: "SERVICE_UNAVAILABLE", 507: "INSUFFICIENT_STORAGE", 500: "INTERNAL_ERROR"}
    assert reply.status_code == (status or 500)
    assert reply.json()["error"]["code"] == codes[reply.status_code]
    assert reply.headers.get("retry-after") == (str(RETRY_AFTER_S) if status == 503 else None)
    assert DETAIL not in reply.text + log_stream.getvalue()
