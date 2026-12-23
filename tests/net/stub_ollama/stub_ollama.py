"""Deterministic stand-in for the Ollama HTTP API subset used by the local provider.

Standard library only. The same request always gives the same answer, so the network
capture suite can run without downloading a real model.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "0.0.0-stub"
CREATED_AT = "2026-01-01T00:00:00Z"
DEFAULT_MODELS = "stub-text:latest,stub-vision:latest"
MAX_BODY_BYTES = 32 * 1024 * 1024
CONTEXT_LENGTH = 8192
NANOSECONDS_PER_TOKEN = 1_000_000

JsonObject = dict[str, object]

#: One entry per accepted chat request, so a test can prove that a job really ran.
CHAT_CALLS: list[str] = []


def configured_models() -> list[str]:
    """Return the model names this server claims to have installed."""
    raw = os.environ.get("PF_STUB_MODELS", DEFAULT_MODELS)
    return [name.strip() for name in raw.split(",") if name.strip()]


def canonical_name(name: str) -> str:
    """Add the implicit tag the way Ollama does."""
    return name if ":" in name else f"{name}:latest"


def capabilities(model: str) -> list[str]:
    """Report vision only for models whose name says so."""
    return ["completion", "vision"] if "vision" in model else ["completion"]


def message_list(payload: JsonObject) -> list[JsonObject]:
    """Return the well-formed chat messages of a request."""
    raw = payload.get("messages")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def reply_words(messages: list[JsonObject]) -> list[str]:
    """Build an answer that depends only on the conversation content."""
    canonical = json.dumps(messages, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    return ["Local", "stub", "answer", digest]


def token_limit(payload: JsonObject) -> int | None:
    """Return options.num_predict when it is a positive integer."""
    options = payload.get("options")
    if not isinstance(options, dict):
        return None
    limit = options.get("num_predict")
    return limit if isinstance(limit, int) and limit > 0 else None


def chat_events(model: str, payload: JsonObject) -> Iterator[JsonObject]:
    """Yield the content events followed by the closing usage event."""
    messages = message_list(payload)
    words = reply_words(messages)
    limit = token_limit(payload)
    kept = words if limit is None else words[:limit]
    for index, word in enumerate(kept):
        text = word if index == 0 else f" {word}"
        yield {
            "model": model,
            "created_at": CREATED_AT,
            "message": {"role": "assistant", "content": text},
            "done": False,
        }
    prompt_tokens = sum(len(str(item.get("content", "")).split()) for item in messages)
    prompt_duration = prompt_tokens * NANOSECONDS_PER_TOKEN
    eval_duration = len(kept) * NANOSECONDS_PER_TOKEN
    yield {
        "model": model,
        "created_at": CREATED_AT,
        "message": {"role": "assistant", "content": ""},
        "done": True,
        "done_reason": "stop" if len(kept) == len(words) else "length",
        "total_duration": prompt_duration + eval_duration,
        "load_duration": 0,
        "prompt_eval_count": prompt_tokens,
        "prompt_eval_duration": prompt_duration,
        "eval_count": len(kept),
        "eval_duration": eval_duration,
    }


def joined_answer(events: list[JsonObject]) -> JsonObject:
    """Merge a stream into the single object of a non-streaming answer."""
    parts: list[str] = []
    for event in events:
        message = event["message"]
        if isinstance(message, dict):
            parts.append(str(message["content"]))
    return {**events[-1], "message": {"role": "assistant", "content": "".join(parts)}}


class StubHandler(BaseHTTPRequestHandler):
    """Serve version, tags, show and chat."""

    protocol_version = "HTTP/1.1"
    server_version = "ollama-stub"

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Keep request lines out of the container log."""

    def do_GET(self) -> None:
        """Answer the health, version and model list requests."""
        if self.path == "/stub/chat-count":
            self._send_json(HTTPStatus.OK, {"count": len(CHAT_CALLS)})
        elif self.path == "/api/version":
            self._send_json(HTTPStatus.OK, {"version": VERSION})
        elif self.path == "/api/tags":
            models = [self._tag_entry(name) for name in configured_models()]
            self._send_json(HTTPStatus.OK, {"models": models})
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        """Answer the model detail and chat requests."""
        payload = self._read_json()
        if payload is None:
            return
        if self.path not in {"/api/show", "/api/chat"}:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        model = canonical_name(str(payload.get("model", "")))
        if model not in {canonical_name(name) for name in configured_models()}:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"model '{model}' not found"})
        elif self.path == "/api/show":
            self._send_json(HTTPStatus.OK, self._model_details(model))
        else:
            CHAT_CALLS.append(model)
            self._send_chat(model, payload)

    def _send_chat(self, model: str, payload: JsonObject) -> None:
        if payload.get("stream", True) is False:
            answer = joined_answer(list(chat_events(model, payload)))
            self._send_json(HTTPStatus.OK, answer)
        else:
            self._send_stream(chat_events(model, payload))

    @staticmethod
    def _tag_entry(name: str) -> JsonObject:
        model = canonical_name(name)
        return {
            "name": model,
            "model": model,
            "modified_at": CREATED_AT,
            "size": 0,
            "digest": hashlib.sha256(model.encode("utf-8")).hexdigest(),
        }

    @staticmethod
    def _model_details(model: str) -> JsonObject:
        return {
            "capabilities": capabilities(model),
            "details": {"family": "stub", "format": "gguf"},
            "model_info": {
                "general.architecture": "stub",
                "stub.context_length": CONTEXT_LENGTH,
            },
        }

    def _read_json(self) -> JsonObject | None:
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > MAX_BODY_BYTES:
            self.close_connection = True
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid content length"})
            return None
        try:
            payload = json.loads(self.rfile.read(int(length)))
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid request body"})
            return None
        return payload

    def _send_json(self, status: HTTPStatus, body: JsonObject) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_stream(self, events: Iterator[JsonObject]) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for event in events:
            line = json.dumps(event).encode("utf-8") + b"\n"
            self.wfile.write(f"{len(line):x}\r\n".encode("ascii") + line + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")


def main() -> None:
    """Listen on the address given by the container environment."""
    host = os.environ.get("PF_STUB_HOST", "127.0.0.1")
    port = int(os.environ.get("PF_STUB_PORT", "11434"))
    with ThreadingHTTPServer((host, port), StubHandler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
