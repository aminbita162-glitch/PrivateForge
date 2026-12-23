"""OpenAI adapter against synthetic fixtures served over loopback (C12, V9, G06)."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from pathlib import Path

import httpx2
import pytest
from openai import APIConnectionError, APIError, APITimeoutError

from app.services.providers.base import (
    DomainEvent,
    Done,
    ErrorCode,
    Payload,
    RawImage,
    ReasoningDelta,
    SanitizedImage,
    StreamError,
    TextDelta,
    Turn,
    Usage,
)
from app.services.providers.openai_adapter import (
    OpenAIProvider,
    _data_url,
    _timeout,
    build_http_client,
    map_exception,
)
from tests.providers.upstream import (
    CHAT_SUCCESS,
    PAYLOAD,
    RESPONSES_SUCCESS,
    USAGE,
    Upstream,
    chat_chunk,
    config_for,
    direct_provider,
    finished,
    serve,
    sse,
    text_delta,
)

CHAT = replace(PAYLOAD, api_flavor="chat_completions")
OK: list[DomainEvent] = [TextDelta("Hel"), TextDelta("lo"), Usage(11, 7), Done()]


async def collect(provider: OpenAIProvider, payload: Payload = PAYLOAD) -> list[DomainEvent]:
    try:
        return [event async for event in provider.stream(payload)]
    finally:
        await provider.aclose()


async def run(tmp_path: Path, upstream: Upstream, payload: Payload = PAYLOAD) -> list[DomainEvent]:
    async with serve(upstream):
        return await collect(direct_provider(tmp_path, upstream), payload)


async def test_responses_success_and_request_parameters(tmp_path: Path) -> None:
    upstream = Upstream(sse(RESPONSES_SUCCESS))
    assert await run(tmp_path, upstream) == [ReasoningDelta("thinking"), *OK]
    [(line, body)] = upstream.requests
    assert line == "POST /v1/responses HTTP/1.1"
    assert body == {
        "model": "synthetic-model",
        "input": [
            {"role": "system", "content": "be brief", "type": "message"},
            {"role": "user", "content": "hi", "type": "message"},
            {"role": "assistant", "content": "yes?", "type": "message"},
        ],
        "max_output_tokens": 64,
        "tools": [],
        "store": False,
        "stream": True,
    }


async def test_chat_success_and_request_parameters(tmp_path: Path) -> None:
    upstream = Upstream(sse(CHAT_SUCCESS, done=True))
    assert await run(tmp_path, upstream, CHAT) == OK
    [(line, body)] = upstream.requests
    assert line == "POST /v1/chat/completions HTTP/1.1"
    assert body == {
        "model": "synthetic-model",
        "messages": [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "yes?"},
        ],
        "max_completion_tokens": 64,
        "store": False,
        "stream": True,
        "stream_options": {"include_usage": True},
    }


def with_images(payload: Payload, *images: SanitizedImage | RawImage) -> Payload:
    return replace(payload, turns=(Turn("user", "look", images),))


async def test_a_sanitized_image_is_sent_inline(tmp_path: Path) -> None:
    picture = SanitizedImage(uuid.UUID(int=1), b"pixels")
    url = "data:image/png;base64,cGl4ZWxz"
    upstream = Upstream(sse(RESPONSES_SUCCESS))
    await run(tmp_path, upstream, with_images(PAYLOAD, picture))
    assert upstream.requests[0][1]["input"][0]["content"] == [
        {"type": "input_text", "text": "look"},
        {"type": "input_image", "detail": "auto", "image_url": url},
    ]
    upstream = Upstream(sse(CHAT_SUCCESS, done=True))
    await run(tmp_path, upstream, with_images(CHAT, picture))
    assert upstream.requests[0][1]["messages"][0]["content"] == [
        {"type": "text", "text": "look"},
        {"type": "image_url", "image_url": {"url": url}},
    ]


@pytest.mark.parametrize("payload", [PAYLOAD, CHAT])
async def test_an_original_image_never_reaches_the_connection(
    tmp_path: Path, payload: Payload
) -> None:
    """Runtime guard; a sanitized picture next to it does not help."""
    raw = RawImage(uuid.UUID(int=1), b"original", "image/png")
    upstream = Upstream(sse(RESPONSES_SUCCESS))
    bad = with_images(payload, SanitizedImage(uuid.UUID(int=2), b"pixels"), raw)
    assert await run(tmp_path, upstream, bad) == [StreamError(ErrorCode.PRIVACY_BLOCKED)]
    assert upstream.requests == []


def test_the_type_checker_refuses_an_original_image() -> None:
    """mypy --strict reports an unused ignore, so this line fails there without the guard."""
    raw = RawImage(uuid.UUID(int=1), b"original", "image/png")
    _data_url(raw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("last", "expected"),
    [
        (
            finished("response.failed", error={"code": "server_error", "message": "m"}),
            [StreamError(ErrorCode.PROVIDER_5XX)],
        ),
        (
            finished("response.failed", error={"code": "invalid_prompt", "message": "m"}),
            [StreamError(ErrorCode.PROVIDER_CONTENT)],
        ),
        (
            {"type": "error", "code": "rate_limit_exceeded", "message": "m", "sequence_number": 2},
            [StreamError(ErrorCode.PROVIDER_RATE_LIMIT)],
        ),
        (
            finished(
                "response.incomplete",
                incomplete_details={"reason": "max_output_tokens"},
                usage=USAGE,
            ),
            [Usage(11, 7), Done()],
        ),
        (
            finished("response.incomplete", incomplete_details={"reason": "content_filter"}),
            [StreamError(ErrorCode.PROVIDER_CONTENT)],
        ),
        (None, [StreamError(ErrorCode.PROVIDER_5XX)]),
    ],
)
async def test_responses_endings(
    tmp_path: Path, last: dict[str, object] | None, expected: list[DomainEvent]
) -> None:
    events = [text_delta("a"), *([] if last is None else [last])]
    assert await run(tmp_path, Upstream(sse(events))) == [TextDelta("a"), *expected]


@pytest.mark.parametrize(
    ("finish", "code"),
    [(None, ErrorCode.PROVIDER_5XX), ("content_filter", ErrorCode.PROVIDER_CONTENT)],
)
async def test_chat_endings(tmp_path: Path, finish: str | None, code: ErrorCode) -> None:
    upstream = Upstream(sse([chat_chunk("a"), chat_chunk(finish=finish)], done=True))
    assert await run(tmp_path, upstream, CHAT) == [TextDelta("a"), StreamError(code)]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, ErrorCode.PROVIDER_CONTENT),
        (401, ErrorCode.PROVIDER_AUTH),
        (403, ErrorCode.PROVIDER_AUTH),
        (404, ErrorCode.PROVIDER_CONTENT),
        (429, ErrorCode.PROVIDER_RATE_LIMIT),
        (500, ErrorCode.PROVIDER_5XX),
        (503, ErrorCode.PROVIDER_5XX),
    ],
)
async def test_http_status_taxonomy(tmp_path: Path, status: int, code: ErrorCode) -> None:
    body = json.dumps({"error": {"message": "synthetic", "type": "x"}}).encode()
    upstream = Upstream(body, status)
    assert await run(tmp_path, upstream) == [StreamError(code)]
    assert len(upstream.requests) == 1  # the SDK itself never retries


async def test_broken_event_data_is_a_server_error(tmp_path: Path) -> None:
    result = await run(tmp_path, Upstream(b"data: {broken\n\n"))
    assert result == [StreamError(ErrorCode.PROVIDER_5XX)]


def test_timeouts() -> None:
    """C12: connect 10 s, read 120 s, Reasoning 600 s."""
    assert (_timeout(reasoning=False).connect, _timeout(reasoning=False).read) == (10.0, 120.0)
    assert _timeout(reasoning=True).read == 600.0
    request = httpx2.Request("POST", "http://test.invalid")
    for exc in (APITimeoutError(request), httpx2.ReadTimeout("x"), httpx2.ConnectTimeout("x")):
        assert map_exception(exc).code is ErrorCode.PROVIDER_TIMEOUT
    dropped = APIConnectionError(request=request)
    assert map_exception(dropped).code is ErrorCode.PROVIDER_5XX
    limited = APIError("x", request, body={"code": "rate_limit_exceeded"})
    assert map_exception(limited).code is ErrorCode.PROVIDER_RATE_LIMIT


@pytest.mark.parametrize("status", [403, 407])
async def test_proxy_refusal_is_network_blocked(tmp_path: Path, status: int) -> None:
    """The real client (TLS, CONNECT, credentials) against a proxy that says no."""
    async with serve(Upstream(status=status)) as proxy:
        config = config_for(tmp_path, "https://api.openai.com/v1", f"127.0.0.1:{proxy.port}")
        result = await collect(OpenAIProvider(config))
    assert result == [StreamError(ErrorCode.NETWORK_BLOCKED)]
    assert proxy.head[0].startswith("CONNECT api.openai.com:443 ")
    assert "proxy-authorization: basic " in proxy.head[0].lower()


async def test_unreachable_proxy_is_network_blocked(tmp_path: Path) -> None:
    async with serve(Upstream()) as proxy:
        port = proxy.port
    config = config_for(tmp_path, "https://api.openai.com/v1", f"127.0.0.1:{port}")
    result = await collect(OpenAIProvider(config))
    assert result == [StreamError(ErrorCode.NETWORK_BLOCKED)]


async def test_client_ignores_proxy_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    client = build_http_client(config_for(tmp_path, "https://api.openai.com/v1"))
    assert client.trust_env is False
    assert client.follow_redirects is False
    await client.aclose()


async def test_closing_the_stream_closes_the_connection(tmp_path: Path) -> None:
    upstream = Upstream(sse([text_delta("a")]), hold=True)
    async with serve(upstream):
        provider = direct_provider(tmp_path, upstream)
        stream = provider.stream(PAYLOAD)
        assert await anext(stream) == TextDelta("a")
        assert upstream.open_connections == 1
        async with asyncio.timeout(2):
            await stream.aclose()
            while upstream.open_connections:
                await asyncio.sleep(0)
        await provider.aclose()


def test_an_empty_key_is_refused(tmp_path: Path) -> None:
    config = config_for(tmp_path, "https://api.openai.com/v1")
    config.api_key_file.write_text("\n", encoding="utf-8")
    with pytest.raises(ValueError, match="secret file is empty"):
        OpenAIProvider(config, httpx2.AsyncClient())
