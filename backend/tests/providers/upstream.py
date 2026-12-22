"""Synthetic upstream: a loopback HTTP server that speaks the SSE formats of the SDK.

All bodies are hand-written ("synthetic", C12), not recorded. The server counts open
connections, so tests can prove that cancelling a stream closes the upstream connection.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2

from app.services.providers.base import Payload, Turn
from app.services.providers.openai_adapter import OpenAIConfig, OpenAIProvider

PAYLOAD = Payload(
    model_id="synthetic-model",
    api_flavor="responses",
    turns=(Turn("system", "be brief"), Turn("user", "hi"), Turn("assistant", "yes?")),
    max_output_tokens=64,
)


def sse(events: Sequence[dict[str, Any]], *, done: bool = False) -> bytes:
    lines = [
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
        if "type" in event
        else f"data: {json.dumps(event)}\n\n"
        for event in events
    ]
    return ("".join(lines) + ("data: [DONE]\n\n" if done else "")).encode()


def response_object(status: str, **extra: object) -> dict[str, Any]:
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
        **extra,
    }


USAGE = {
    "input_tokens": 11,
    "output_tokens": 7,
    "total_tokens": 18,
    "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
    "output_tokens_details": {"reasoning_tokens": 2},
}


def text_delta(text: str, number: int = 1) -> dict[str, Any]:
    return {
        "type": "response.output_text.delta",
        "content_index": 0,
        "output_index": 0,
        "item_id": "msg_synthetic",
        "logprobs": [],
        "delta": text,
        "sequence_number": number,
    }


def finished(kind: str, **extra: object) -> dict[str, Any]:
    status = kind.rpartition(".")[2]
    return {"type": kind, "sequence_number": 9, "response": response_object(status, **extra)}


RESPONSES_SUCCESS = [
    {"type": "response.created", "sequence_number": 0, "response": response_object("in_progress")},
    {
        "type": "response.reasoning_summary_text.delta",
        "item_id": "rs_synthetic",
        "output_index": 0,
        "summary_index": 0,
        "delta": "thinking",
        "sequence_number": 1,
    },
    text_delta("Hel", 2),
    text_delta("lo", 3),
    finished("response.completed", usage=USAGE),
]


def chat_chunk(
    content: str | None = None, finish: str | None = None, *, usage: bool = False
) -> dict[str, Any]:
    delta: dict[str, Any] = {} if content is None else {"content": content}
    chunk: dict[str, Any] = {
        "id": "chatcmpl_synthetic",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "synthetic-model",
        "choices": [] if usage else [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    if usage:
        chunk["usage"] = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    return chunk


CHAT_SUCCESS = [
    chat_chunk("Hel"),
    chat_chunk("lo"),
    chat_chunk(finish="stop"),
    chat_chunk(usage=True),
]


@dataclass
class Upstream:
    """One canned answer for every request; `hold` keeps the connection open after it."""

    body: bytes = b""
    status: int = 200
    hold: bool = False
    port: int = 0
    open_connections: int = 0
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    head: list[str] = field(default_factory=list)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.open_connections += 1
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            self.head.append(head)
            line = head.split("\r\n", 1)[0]
            length = next(
                (
                    int(row.split(":", 1)[1])
                    for row in head.split("\r\n")
                    if row.lower().startswith("content-length:")
                ),
                0,
            )
            raw = await reader.readexactly(length)
            self.requests.append((line, json.loads(raw) if raw else {}))
            kind = "text/event-stream" if self.status == 200 else "application/json"
            writer.write(
                f"HTTP/1.1 {self.status} X\r\nContent-Type: {kind}\r\n"
                "Connection: close\r\n\r\n".encode()
                + self.body
            )
            await writer.drain()
            if self.hold:
                await reader.read()
        except (ConnectionError, asyncio.IncompleteReadError):
            return
        finally:
            self.open_connections -= 1
            writer.close()


@asynccontextmanager
async def serve(upstream: Upstream) -> AsyncIterator[Upstream]:
    server = await asyncio.start_server(upstream.handle, "127.0.0.1", 0)
    upstream.port = server.sockets[0].getsockname()[1]
    try:
        yield upstream
    finally:
        server.close()


def write_secrets(directory: Path) -> tuple[Path, Path]:
    """Valid format, invalid value (R-013)."""
    key, auth = directory / "api_key", directory / "proxy_auth"
    key.write_text("synthetic-" + "0" * 12 + "\n", encoding="utf-8")
    auth.write_text("backend:" + "p" * 12 + "\n", encoding="utf-8")
    return key, auth


def config_for(directory: Path, base_url: str, proxy: str = "127.0.0.1:9") -> OpenAIConfig:
    key, auth = write_secrets(directory)
    return OpenAIConfig(base_url, key, proxy, auth)


def direct_provider(directory: Path, upstream: Upstream) -> OpenAIProvider:
    """The adapter talking to the loopback server without the proxy hop."""
    config = config_for(directory, f"http://127.0.0.1:{upstream.port}/v1")
    return OpenAIProvider(config, httpx2.AsyncClient(trust_env=False))
