"""Error envelope and handlers (C5). Validation errors never echo input (R-066)."""

from __future__ import annotations

import errno
import re
import socket
from http import HTTPStatus
from typing import Any, Final

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = structlog.get_logger("app.errors")

STATUS_CODES: Final[dict[int, str]] = {
    400: "BAD_REQUEST",
    401: "UNAUTHENTICATED",
    402: "BUDGET_EXCEEDED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    423: "LOCKED",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    503: "SERVICE_UNAVAILABLE",
    507: "INSUFFICIENT_STORAGE",
}
#: Seconds after which a client may try again when a dependency is gone.
RETRY_AFTER_S: Final = 5
_TRY_LATER: Final = 503
_NO_SPACE: Final = frozenset({errno.ENOSPC, errno.EDQUOT})
_UNREACHABLE: Final = frozenset({errno.ENETUNREACH, errno.EHOSTUNREACH})


class ApiError(StarletteHTTPException):
    """An HTTP error with its own envelope code; carries no user content."""

    def __init__(
        self,
        status_code: int,
        code: str,
        *,
        details: object | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, headers=headers)
        self.code = code
        self.details = details


_SAFE_LOC_PART: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_MASKED: Final = "*"


def code_for_status(status: int) -> str:
    return STATUS_CODES.get(status, f"HTTP_{status}")


def request_id_of(request: Request) -> str | None:
    value = request.scope.get("state", {}).get("request_id")
    return value if isinstance(value, str) else None


def error_body(
    code: str, message: str, request_id: str | None, details: object | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message, "request_id": request_id}
    if details is not None:
        error["details"] = details
    return {"error": error}


def _sanitize_loc(loc: tuple[int | str, ...], error_type: str) -> list[int | str]:
    """Keep structural location parts only; anything that may be user data is masked.

    For extra_forbidden the last part is the submitted (unknown) key itself.
    """
    parts: list[int | str] = []
    for index, part in enumerate(loc):
        is_last = index == len(loc) - 1
        if isinstance(part, int):
            parts.append(part)
        elif (error_type == "extra_forbidden" and is_last) or not _SAFE_LOC_PART.match(part):
            parts.append(_MASKED)
        else:
            parts.append(part)
    return parts


def sanitize_validation_errors(errors: object) -> list[dict[str, object]]:
    """Reduce validation errors to {loc, type}: drops input, ctx, msg and url."""
    sanitized: list[dict[str, object]] = []
    if not isinstance(errors, list | tuple):
        return sanitized
    for err in errors:
        if not isinstance(err, dict):
            continue
        error_type = str(err.get("type", "invalid"))
        raw_loc = err.get("loc", ())
        loc = (
            tuple(p for p in raw_loc if isinstance(p, int | str))
            if isinstance(raw_loc, list | tuple)
            else ()
        )
        sanitized.append({"loc": _sanitize_loc(loc, error_type), "type": error_type})
    return sanitized


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    status = exc.status_code if isinstance(exc, StarletteHTTPException) else 500
    headers = exc.headers if isinstance(exc, StarletteHTTPException) else None
    code = exc.code if isinstance(exc, ApiError) else code_for_status(status)
    details = exc.details if isinstance(exc, ApiError) else None
    body = error_body(code, HTTPStatus(status).phrase, request_id_of(request), details)
    return JSONResponse(body, status_code=status, headers=headers)


async def _validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    raw = exc.errors() if isinstance(exc, RequestValidationError) else []
    body = error_body(
        "VALIDATION_ERROR",
        "Request validation failed",
        request_id_of(request),
        details=sanitize_validation_errors(raw),
    )
    return JSONResponse(body, status_code=422)


def is_storage_full(exc: OSError) -> bool:
    return exc.errno in _NO_SPACE


def environment_status(exc: Exception) -> int | None:
    """503: database or service gone, 507: volume full, None: a bug (CH-2, CH-3)."""
    if isinstance(exc, OSError):
        if is_storage_full(exc):
            return 507
        # TimeoutError and the resolver errors of a stopped container are OSErrors as well.
        unreachable = isinstance(exc, ConnectionError | TimeoutError | socket.gaierror)
        return 503 if unreachable or exc.errno in _UNREACHABLE else None
    if isinstance(exc, OperationalError | InterfaceError | PoolTimeoutError):
        return 503
    return 503 if isinstance(exc, DBAPIError) and exc.connection_invalidated else None


async def _environment_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Fail fast with a status that says what to do; the text of the error stays here."""
    status = environment_status(exc)
    if status is None:
        return await _unhandled_exception_handler(request, exc)
    log.error(
        "request.dependency_failed",
        error_type=type(exc).__name__,
        status=status,
        request_id=request_id_of(request),
    )
    body = error_body(code_for_status(status), HTTPStatus(status).phrase, request_id_of(request))
    headers = {"Retry-After": str(RETRY_AFTER_S)} if status == _TRY_LATER else None
    return JSONResponse(body, status_code=status, headers=headers)


async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    log.error(
        "request.unhandled_error",
        error_type=type(exc).__name__,
        request_id=request_id_of(request),
    )
    body = error_body("INTERNAL_ERROR", "Internal error", request_id_of(request))
    return JSONResponse(body, status_code=500)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(SQLAlchemyError, _environment_exception_handler)
    app.add_exception_handler(OSError, _environment_exception_handler)
    app.add_exception_handler(Exception, _unhandled_exception_handler)
