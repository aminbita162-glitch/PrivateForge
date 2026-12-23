"""Local model provider (Phase 11 D2): Ollama over the internal model network.

There is no fallback: when the local model cannot answer, the stream ends with an explicit
error and no other provider is asked (C12). Nothing from a payload or a server message is
logged or kept in an error.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncGenerator
from http import HTTPStatus
from typing import Final

import httpx2

from app.services.providers.base import (
    DomainEvent,
    Done,
    ErrorCode,
    Payload,
    ReasoningDelta,
    StreamError,
    TextDelta,
    Turn,
    Usage,
)

CONNECT_TIMEOUT_S: Final = 10.0
READ_TIMEOUT_S: Final = 120.0
REASONING_READ_TIMEOUT_S: Final = 600.0
PROBE_TIMEOUT_S: Final = 3.0

for _name in ("httpx2", "httpcore2"):
    logging.getLogger(_name).setLevel(logging.WARNING)


def build_local_client(base_url: str) -> httpx2.AsyncClient:
    """Direct client: no proxy, no environment lookups, no redirects to another host."""
    return httpx2.AsyncClient(base_url=base_url, trust_env=False, follow_redirects=False)


def _timeout(*, reasoning: bool) -> httpx2.Timeout:
    read = REASONING_READ_TIMEOUT_S if reasoning else READ_TIMEOUT_S
    return httpx2.Timeout(read, connect=CONNECT_TIMEOUT_S)


def _object(raw: str | bytes) -> dict[str, object]:
    value: object = json.loads(raw)
    if not isinstance(value, dict):
        msg = "the local model server sent something other than a JSON object"
        raise TypeError(msg)
    return value


def _count(value: object) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def map_status(status: int) -> StreamError:
    """HTTP status => taxonomy code; 404 means that the model is not installed."""
    if status == HTTPStatus.NOT_FOUND:
        return StreamError(ErrorCode.PROVIDER_UNAVAILABLE)
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        return StreamError(ErrorCode.PROVIDER_RATE_LIMIT)
    if HTTPStatus.BAD_REQUEST <= status < HTTPStatus.INTERNAL_SERVER_ERROR:
        return StreamError(ErrorCode.PROVIDER_CONTENT)
    return StreamError(ErrorCode.PROVIDER_5XX)


def map_exception(exc: Exception) -> StreamError:
    """Transport exception => taxonomy code; an absent server is reported as such."""
    if isinstance(exc, httpx2.ConnectError | httpx2.ConnectTimeout):
        return StreamError(ErrorCode.PROVIDER_UNAVAILABLE)
    if isinstance(exc, httpx2.TimeoutException):
        return StreamError(ErrorCode.PROVIDER_TIMEOUT)
    return StreamError(ErrorCode.PROVIDER_5XX)


def map_line(line: str) -> list[DomainEvent]:
    """One line of the chat stream => domain events."""
    if not line.strip():
        return []
    body = _object(line)
    if "error" in body:
        return [StreamError(ErrorCode.PROVIDER_5XX)]
    events: list[DomainEvent] = []
    message = body.get("message")
    if isinstance(message, dict):
        thinking, content = message.get("thinking"), message.get("content")
        if isinstance(thinking, str) and thinking:
            events.append(ReasoningDelta(thinking))
        if isinstance(content, str) and content:
            events.append(TextDelta(content))
    if body.get("done") is True:
        tokens_in, tokens_out = body.get("prompt_eval_count"), body.get("eval_count")
        events += [Usage(_count(tokens_in), _count(tokens_out)), Done()]
    return events


def _message(turn: Turn) -> dict[str, object]:
    """The local model may see originals: nothing leaves this host (C8, owner choice b)."""
    message: dict[str, object] = {"role": turn.role, "content": turn.content}
    if turn.images:
        message["images"] = [
            base64.b64encode(image.content).decode("ascii") for image in turn.images
        ]
    return message


def _chat_request(payload: Payload) -> dict[str, object]:
    return {
        "model": payload.model_id,
        "messages": [_message(turn) for turn in payload.turns],
        "stream": True,
        "options": {"num_predict": payload.max_output_tokens},
    }


class LocalProvider:
    """Streams from the local model server; without one every call is PROVIDER_UNAVAILABLE."""

    def __init__(
        self, base_url: str | None = None, http_client: httpx2.AsyncClient | None = None
    ) -> None:
        self._http = http_client
        if self._http is None and base_url is not None:
            self._http = build_local_client(base_url)

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def healthy(self) -> bool:
        """Health probe: does the server answer its version request in time?"""
        if self._http is None:
            return False
        try:
            response = await self._http.get("/api/version", timeout=PROBE_TIMEOUT_S)
        except httpx2.HTTPError:
            return False
        return response.status_code == HTTPStatus.OK

    async def supports_vision(self, model_id: str) -> bool | None:
        """Vision capability of an installed model; None when the server cannot tell."""
        if self._http is None:
            return None
        try:
            response = await self._http.post(
                "/api/show", json={"model": model_id}, timeout=PROBE_TIMEOUT_S
            )
            if response.status_code != HTTPStatus.OK:
                return None
            capabilities = _object(response.content).get("capabilities")
        except (httpx2.HTTPError, ValueError, TypeError):
            return None
        return "vision" in capabilities if isinstance(capabilities, list) else None

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        if self._http is None:
            yield StreamError(ErrorCode.PROVIDER_UNAVAILABLE)
            return
        try:
            async with self._http.stream(
                "POST",
                "/api/chat",
                json=_chat_request(payload),
                timeout=_timeout(reasoning=payload.reasoning),
            ) as response:
                if response.status_code != HTTPStatus.OK:
                    yield map_status(response.status_code)
                    return
                async for line in response.aiter_lines():
                    for event in map_line(line):
                        yield event
                        if isinstance(event, Done | StreamError):
                            return
        except (httpx2.HTTPError, ValueError, TypeError) as exc:
            yield map_exception(exc)
            return
        # The connection ended before the closing line.
        yield StreamError(ErrorCode.PROVIDER_5XX)
