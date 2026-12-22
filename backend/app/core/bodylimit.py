"""Request body limits (C4): 1 MB JSON, 25 MB multipart with a declared length."""

from __future__ import annotations

from typing import Final

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import ApiError, code_for_status, error_body, request_id_of

MAX_BODY: Final = 1024 * 1024
MAX_MULTIPART: Final = 25 * 1024 * 1024


class BodyLimitMiddleware:
    """Refuses by Content-Length first and counts the received bytes as well."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request = Request(scope)
        multipart = request.headers.get("content-type", "").lower().startswith("multipart/")
        limit = MAX_MULTIPART if multipart else MAX_BODY
        declared = request.headers.get("content-length")
        status = 0
        if declared is None:
            status = 400 if multipart else 0
        elif not (declared.isascii() and declared.isdigit()):
            status = 400
        elif int(declared) > limit:
            status = 413
        if status:
            body = error_body(code_for_status(status), "Request refused", request_id_of(request))
            await JSONResponse(body, status_code=status)(scope, receive, send)
            return
        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise ApiError(413, code_for_status(413))
            return message

        await self._app(scope, counted, send)
