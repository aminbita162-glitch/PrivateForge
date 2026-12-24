"""HTTP base of the two voice services (Phase 14 D1), standard library only.

The services are reached from the backend over an internal network. Nothing of a request is
logged or written to a file: neither the audio, nor a text, nor an address.
"""

from __future__ import annotations

import json
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Final

#: Seconds without progress on the connection before it is dropped.
SOCKET_TIMEOUT_S: Final = 120.0
RETRY_AFTER_S: Final = 5


class RefusalError(Exception):
    """An answer other than 200; `code` is a constant and never holds data of the request."""

    def __init__(self, status: HTTPStatus, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


class VoiceHandler(BaseHTTPRequestHandler):
    """One POST route and the health probe; subclasses implement `answer`."""

    protocol_version = "HTTP/1.1"
    server_version = "voice"
    sys_version = ""
    timeout = SOCKET_TIMEOUT_S
    #: Set by the services.
    route: str = ""
    max_body: int = 0

    def answer(self, body: bytes) -> None:
        raise NotImplementedError

    def log_message(self, format: str, *args: object) -> None:
        """Keep request lines and client errors out of the container log."""

    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_json(HTTPStatus.OK, {"status": "ok"})
        else:
            self.refuse(RefusalError(HTTPStatus.NOT_FOUND, "NOT_FOUND"))

    def do_POST(self) -> None:
        try:
            if self.path != self.route:
                raise RefusalError(HTTPStatus.NOT_FOUND, "NOT_FOUND")
            self.answer(self._body())
        except RefusalError as refusal:
            self.refuse(refusal)

    def refuse(self, refusal: RefusalError) -> None:
        # The body may be unread, so the connection cannot be used again.
        self.close_connection = True
        self.send_json(refusal.status, {"error": refusal.code})

    def _body(self) -> bytes:
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            raise RefusalError(HTTPStatus.LENGTH_REQUIRED, "LENGTH_REQUIRED")
        if int(length) > self.max_body:
            raise RefusalError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "TOO_LARGE")
        body = self.rfile.read(int(length))
        if len(body) != int(length):
            raise ConnectionAbortedError
        return body

    def send_json(self, status: HTTPStatus, value: dict[str, object]) -> None:
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if status == HTTPStatus.SERVICE_UNAVAILABLE:
            self.send_header("Retry-After", str(RETRY_AFTER_S))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)


class VoiceServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: object) -> None:
        """The connection is closed, so the client sees a cut answer; only the type is logged.

        The default prints the address and a trace. A client that left is no event.
        """
        error = sys.exception()
        if not isinstance(error, ConnectionError | TimeoutError):
            sys.stderr.write(f"voice: request failed: {type(error).__name__}\n")
