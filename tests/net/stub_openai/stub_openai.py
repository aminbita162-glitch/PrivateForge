"""Stand-in for the external provider: the positive control of the LOCAL_ONLY capture.

Standard library only. It answers the streaming Responses API over TLS and logs one
"REQUEST" line per request, so the suite can count what reached it.
"""

from __future__ import annotations

import json
import os
import ssl
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWER = "Hello from the mock"


def response_object(status: str) -> dict[str, object]:
    usage = {
        "input_tokens": 5,
        "output_tokens": 4,
        "total_tokens": 9,
        "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    }
    return {
        "id": "resp_synthetic",
        "object": "response",
        "created_at": 0,
        "model": "synthetic-model",
        "output": [],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "status": status,
        "usage": usage if status == "completed" else None,
    }


def events() -> list[dict[str, object]]:
    return [
        {
            "type": "response.created",
            "sequence_number": 0,
            "response": response_object("in_progress"),
        },
        {
            "type": "response.output_text.delta",
            "content_index": 0,
            "output_index": 0,
            "item_id": "msg_synthetic",
            "logprobs": [],
            "delta": ANSWER,
            "sequence_number": 1,
        },
        {
            "type": "response.completed",
            "sequence_number": 2,
            "response": response_object("completed"),
        },
    ]


class MockHandler(BaseHTTPRequestHandler):
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        sys.stdout.write(f"REQUEST {self.command} {self.path} {code}\n")
        sys.stdout.flush()

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = "".join(
            f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events()
        ).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(os.environ["PF_MOCK_CERT"], os.environ["PF_MOCK_KEY"])
    address = (os.environ.get("PF_MOCK_HOST", "127.0.0.1"), 443)
    with ThreadingHTTPServer(address, MockHandler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
