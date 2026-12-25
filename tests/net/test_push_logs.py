"""infra/observability/push_logs.py: lines of the engine become entries of Loki (Phase 15 D2)."""

from __future__ import annotations

import io
import json
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

import push_logs

LINE = "2026-01-02T03:04:05.000000678Z "


class Loki(HTTPServer):
    status = 204

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.received: list[tuple[str, dict[str, Any]]] = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        assert isinstance(self.server, Loki)
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append((self.path, json.loads(body)))
        self.send_response(self.server.status)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        """Quiet."""


@pytest.fixture
def loki() -> Iterator[Loki]:
    server = Loki()
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def run(monkeypatch: pytest.MonkeyPatch, server: Loki, content: bytes) -> int:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(content)))
    return push_logs.main([f"http://127.0.0.1:{server.server_address[1]}", "backend"])


def test_the_time_keeps_its_nanoseconds() -> None:
    assert push_logs.entry(LINE + '{"a": 1}\n') == ("1767323045000000678", '{"a": 1}')
    assert push_logs.entry("2026-01-02T03:04:05.5Z x") == ("1767323045500000000", "x")
    assert push_logs.entry("2026-01-02T03:04:05Z x") == ("1767323045000000000", "x")


@pytest.mark.parametrize("line", ["", "\n", "no time here\n", "2026-01-02 03:04:05Z x"])
def test_a_line_without_the_time_of_the_engine_is_no_entry(line: str) -> None:
    assert push_logs.entry(line) is None


def test_long_lines_and_requests_stay_below_the_limits() -> None:
    lines = [LINE + "x" * (push_logs.MAX_LINE + 5)] * 7
    found = list(push_logs.batches(lines))
    assert [len(batch) for batch in found] == [5, 2]
    assert {len(text) for batch in found for _, text in batch} == {push_logs.MAX_LINE}


def test_lines_arrive_with_the_service_as_the_only_label(
    monkeypatch: pytest.MonkeyPatch, loki: Loki
) -> None:
    content = (LINE + "one\n").encode() + LINE.encode() + b"\xff two\n" + LINE.encode() + b"\n"
    assert run(monkeypatch, loki, content) == 0
    [(path, body)] = loki.received
    assert path == "/loki/api/v1/push"
    stamp = "1767323045000000678"
    assert body == {
        "streams": [
            {"stream": {"service": "backend"}, "values": [[stamp, "one"], [stamp, "\ufffd two"]]}
        ]
    }


def test_nothing_to_send_is_no_request(monkeypatch: pytest.MonkeyPatch, loki: Loki) -> None:
    assert run(monkeypatch, loki, b"") == 0
    assert loki.received == []


def test_a_refusal_is_an_error(
    monkeypatch: pytest.MonkeyPatch, loki: Loki, capsys: pytest.CaptureFixture[str]
) -> None:
    loki.status = 429
    assert run(monkeypatch, loki, (LINE + "one\n").encode()) == 1
    assert "Loki answered 429" in capsys.readouterr().err
