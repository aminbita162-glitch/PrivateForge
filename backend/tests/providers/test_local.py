"""Local provider against a scripted Ollama API: mapping, errors, probes (Phase 11 D2)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import replace

import httpx2
import pytest

from app.services.providers.base import (
    DomainEvent,
    Done,
    ErrorCode,
    RawImage,
    ReasoningDelta,
    StreamError,
    TextDelta,
    Turn,
    Usage,
)
from app.services.providers.local import LocalProvider, build_local_client
from tests.providers.upstream import PAYLOAD

BASE_URL = "http://ollama:11434"

Handler = Callable[[httpx2.Request], httpx2.Response]


def provider(handler: Handler) -> LocalProvider:
    transport = httpx2.MockTransport(handler)
    return LocalProvider(http_client=httpx2.AsyncClient(base_url=BASE_URL, transport=transport))


def answering(status: int, body: str) -> LocalProvider:
    return provider(lambda _: httpx2.Response(status, text=body))


def failing(error: type[httpx2.TransportError]) -> LocalProvider:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise error("synthetic", request=request)

    return provider(handler)


async def collect(local: LocalProvider) -> list[DomainEvent]:
    events = [event async for event in local.stream(PAYLOAD)]
    await local.aclose()
    return events


def lines(*events: dict[str, object]) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


async def test_stream_maps_text_reasoning_and_usage() -> None:
    body = lines(
        {"message": {"role": "assistant", "content": "", "thinking": "hm"}, "done": False},
        {"message": {"role": "assistant", "content": "Hello"}, "done": False},
        {"message": {"role": "assistant", "content": " there"}, "done": False},
        {
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "prompt_eval_count": 7,
            "eval_count": 2,
        },
        {"message": {"role": "assistant", "content": "after the end"}, "done": False},
    )
    assert await collect(answering(200, "\n" + body)) == [
        ReasoningDelta("hm"),
        TextDelta("Hello"),
        TextDelta(" there"),
        Usage(7, 2),
        Done(),
    ]


async def test_request_goes_to_the_local_chat_route() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, text=lines({"done": True}))

    assert await collect(provider(handler)) == [Usage(0, 0), Done()]
    [request] = seen
    assert str(request.url) == f"{BASE_URL}/api/chat"
    assert json.loads(request.content) == {
        "model": PAYLOAD.model_id,
        "messages": [{"role": turn.role, "content": turn.content} for turn in PAYLOAD.turns],
        "stream": True,
        "options": {"num_predict": PAYLOAD.max_output_tokens},
    }


async def test_the_local_model_may_get_an_original_image() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, text=lines({"done": True}))

    picture = RawImage(uuid.UUID(int=1), b"pixels", "image/png")
    payload = replace(PAYLOAD, turns=(Turn("user", "look", (picture,)),))
    assert [event async for event in provider(handler).stream(payload)][-1] == Done()
    assert json.loads(seen[0].content)["messages"] == [
        {"role": "user", "content": "look", "images": ["cGl4ZWxz"]}
    ]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (302, ErrorCode.PROVIDER_5XX),
        (400, ErrorCode.PROVIDER_CONTENT),
        (404, ErrorCode.PROVIDER_UNAVAILABLE),
        (429, ErrorCode.PROVIDER_RATE_LIMIT),
        (500, ErrorCode.PROVIDER_5XX),
    ],
)
async def test_status_codes(status: int, code: ErrorCode) -> None:
    assert await collect(answering(status, "{}")) == [StreamError(code)]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx2.ConnectError, ErrorCode.PROVIDER_UNAVAILABLE),
        (httpx2.ConnectTimeout, ErrorCode.PROVIDER_UNAVAILABLE),
        (httpx2.ReadTimeout, ErrorCode.PROVIDER_TIMEOUT),
        (httpx2.ReadError, ErrorCode.PROVIDER_5XX),
    ],
)
async def test_transport_errors(error: type[httpx2.TransportError], code: ErrorCode) -> None:
    assert await collect(failing(error)) == [StreamError(code)]


@pytest.mark.parametrize(
    "body", ["", "not json\n", "[1]\n", lines({"error": "synthetic"}), lines({"done": False})]
)
async def test_broken_streams_end_with_an_error(body: str) -> None:
    assert await collect(answering(200, body)) == [StreamError(ErrorCode.PROVIDER_5XX)]


async def test_without_an_address_nothing_is_available() -> None:
    local = LocalProvider()
    assert await collect(local) == [StreamError(ErrorCode.PROVIDER_UNAVAILABLE)]
    assert not await local.healthy()
    assert await local.supports_vision("synthetic") is None


async def test_client_ignores_the_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://egress-gateway:3128")
    client = build_local_client(BASE_URL)
    assert not client.trust_env
    assert not client.follow_redirects
    await client.aclose()


async def test_health_probe() -> None:
    assert await answering(200, "{}").healthy()
    assert not await answering(503, "{}").healthy()
    assert not await failing(httpx2.ConnectError).healthy()
    assert not await LocalProvider("http://127.0.0.1:1").healthy()


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (200, {"capabilities": ["completion", "vision"]}, True),
        (200, {"capabilities": ["completion"]}, False),
        (200, {}, None),
        (404, {"error": "synthetic"}, None),
    ],
)
async def test_vision_capability(
    status: int, body: dict[str, object], expected: bool | None
) -> None:
    assert await answering(status, json.dumps(body)).supports_vision("synthetic") is expected


async def test_vision_is_unknown_when_the_answer_is_unusable() -> None:
    assert await answering(200, "[]").supports_vision("synthetic") is None
    assert await answering(200, "not json").supports_vision("synthetic") is None
    assert await failing(httpx2.ReadTimeout).supports_vision("synthetic") is None
