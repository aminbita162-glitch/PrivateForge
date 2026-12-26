"""Stand-in for the external provider: the positive control of the LOCAL_ONLY capture.

Standard library only. It answers the streaming Responses API over TLS and logs one
"REQUEST" line per request, so the suite can count what reached it. Words in the question choose
another answer for the chaos suite: "chaos-cut" ends the connection after some text, "chaos-slow"
sends one word every half second.
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWER = "Hello from the mock"
CUT_AFTER = 3
SLOW_WORDS = 60
SLOW_DELAY_S = 0.5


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


def delta(text: str, number: int) -> dict[str, object]:
    return {
        "type": "response.output_text.delta",
        "content_index": 0,
        "output_index": 0,
        "item_id": "msg_synthetic",
        "logprobs": [],
        "delta": text,
        "sequence_number": number,
    }


def frame(event: dict[str, object]) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()


def events() -> list[dict[str, object]]:
    return [
        {
            "type": "response.created",
            "sequence_number": 0,
            "response": response_object("in_progress"),
        },
        delta(ANSWER, 1),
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
        asked = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        # Only the last message counts; the ones before are the history of the conversation.
        question = json.dumps(asked["input"][-1:])
        if "chaos-cut" in question or "chaos-slow" in question:
            self._trickle(cut="chaos-cut" in question)
            return
        body = b"".join(frame(event) for event in events())
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _trickle(self, *, cut: bool) -> None:
        """Word by word; with `cut` the connection ends in the middle of the answer."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        if cut:
            # More is promised than ever comes, so the end is a broken connection.
            self.send_header("Content-Length", "1000000")
        self.end_headers()
        self.close_connection = True
        first, _, last = events()
        self.wfile.write(frame(first))
        for number in range(CUT_AFTER if cut else SLOW_WORDS):
            self.wfile.write(frame(delta(f"word{number} ", number + 1)))
            self.wfile.flush()
            time.sleep(0 if cut else SLOW_DELAY_S)
        if not cut:
            self.wfile.write(frame(last))


def main() -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(os.environ["PF_MOCK_CERT"], os.environ["PF_MOCK_KEY"])
    address = (os.environ.get("PF_MOCK_HOST", "127.0.0.1"), 443)
    with ThreadingHTTPServer(address, MockHandler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
