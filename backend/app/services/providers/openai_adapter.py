"""OpenAI adapter (C12): request parameters, SDK event mapping and error taxonomy.

The mapping is written against the types of the pinned SDK. The SDK itself never retries:
app.services.providers.retry owns the retry rules. Nothing from a provider message or a
payload is logged or kept in an error.
"""

from __future__ import annotations

import base64
import logging
import ssl
from collections.abc import AsyncGenerator, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx2
from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AsyncStream,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
)
from openai.types.chat import (
    ChatCompletionAssistantMessageParam,
    ChatCompletionChunk,
    ChatCompletionContentPartImageParam,
    ChatCompletionContentPartParam,
    ChatCompletionContentPartTextParam,
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
)
from openai.types.responses import (
    EasyInputMessageParam,
    ResponseCompletedEvent,
    ResponseErrorEvent,
    ResponseFailedEvent,
    ResponseIncompleteEvent,
    ResponseInputContentParam,
    ResponseInputImageParam,
    ResponseInputItemParam,
    ResponseInputTextParam,
    ResponseReasoningSummaryTextDeltaEvent,
    ResponseRefusalDeltaEvent,
    ResponseStreamEvent,
    ResponseTextDeltaEvent,
)

from app.services.providers.base import (
    DomainEvent,
    Done,
    ErrorCode,
    Payload,
    ReasoningDelta,
    SanitizedImage,
    StreamError,
    TextDelta,
    Turn,
    Usage,
    sanitized_only,
)

#: The only external host the egress gateway admits.
OPENAI_BASE_URL: Final = "https://api.openai.com/v1"
CONNECT_TIMEOUT_S: Final = 10.0
READ_TIMEOUT_S: Final = 120.0
REASONING_READ_TIMEOUT_S: Final = 600.0
_SERVER_ERROR: Final = 500

# The SDK and its HTTP client log requests at DEBUG/INFO; keep them quiet in every setup.
for _name in ("openai", "httpx2", "httpcore2"):
    logging.getLogger(_name).setLevel(logging.WARNING)


@dataclass(frozen=True)
class OpenAIConfig:
    """Where the adapter connects; secrets are read from files when a client is built."""

    base_url: str
    api_key_file: Path
    #: host:port of the egress gateway and the file with "user:password".
    proxy_host: str
    proxy_auth_file: Path


def _secret(path: Path) -> str:
    value = path.read_text(encoding="utf-8").strip()
    if not value:
        msg = "secret file is empty"
        raise ValueError(msg)
    return value


def build_http_client(config: OpenAIConfig) -> httpx2.AsyncClient:
    """HTTP client bound to the egress proxy, TLS verification on, no environment lookups."""
    user, _, password = _secret(config.proxy_auth_file).partition(":")
    return httpx2.AsyncClient(
        proxy=httpx2.Proxy(f"http://{config.proxy_host}", auth=(user, password)),
        verify=ssl.create_default_context(),
        trust_env=False,
        follow_redirects=False,
        # One CONNECT per attempt, so that Squid and egress_audit count the same thing.
        limits=httpx2.Limits(max_keepalive_connections=0),
    )


def _timeout(*, reasoning: bool) -> httpx2.Timeout:
    read = REASONING_READ_TIMEOUT_S if reasoning else READ_TIMEOUT_S
    return httpx2.Timeout(read, connect=CONNECT_TIMEOUT_S)


def map_exception(exc: Exception) -> StreamError:
    """SDK or transport exception => taxonomy code."""
    code = ErrorCode.PROVIDER_5XX
    if isinstance(exc, APITimeoutError | httpx2.TimeoutException):
        code = ErrorCode.PROVIDER_TIMEOUT
    elif isinstance(exc, httpx2.ProxyError | httpx2.ConnectError) or (
        isinstance(exc, APIConnectionError)
        and isinstance(exc.__cause__, httpx2.ProxyError | httpx2.ConnectError)
    ):
        # The proxy is the only route: refused, 403 and 407 all mean a configuration bug.
        code = ErrorCode.NETWORK_BLOCKED
    elif isinstance(exc, RateLimitError):
        code = ErrorCode.PROVIDER_RATE_LIMIT
    elif isinstance(exc, AuthenticationError | PermissionDeniedError):
        code = ErrorCode.PROVIDER_AUTH
    elif isinstance(exc, APIStatusError) and exc.status_code < _SERVER_ERROR:
        code = ErrorCode.PROVIDER_CONTENT
    elif isinstance(exc, APIError) and exc.code is not None:
        return map_error_code(exc.code)
    return StreamError(code)


def map_error_code(code: str | None) -> StreamError:
    """Error code inside a stream (ResponseError.code, ResponseErrorEvent.code)."""
    if code is None or code == "server_error":
        return StreamError(ErrorCode.PROVIDER_5XX)
    if code == "rate_limit_exceeded":
        return StreamError(ErrorCode.PROVIDER_RATE_LIMIT)
    return StreamError(ErrorCode.PROVIDER_CONTENT)


def map_response_event(event: ResponseStreamEvent) -> list[DomainEvent]:
    """Responses API event => domain events; other event types carry nothing we use."""
    if isinstance(event, ResponseTextDeltaEvent | ResponseRefusalDeltaEvent):
        return [TextDelta(event.delta)] if event.delta else []
    if isinstance(event, ResponseReasoningSummaryTextDeltaEvent):
        return [ReasoningDelta(event.delta)]
    if isinstance(event, ResponseErrorEvent):
        return [map_error_code(event.code)]
    if isinstance(event, ResponseCompletedEvent | ResponseIncompleteEvent | ResponseFailedEvent):
        return _response_end(event)
    return []


def _response_end(
    event: ResponseCompletedEvent | ResponseIncompleteEvent | ResponseFailedEvent,
) -> list[DomainEvent]:
    """Usage (when reported) and the final event. A reply cut at max_output_tokens is done."""
    response = event.response
    end: DomainEvent = Done()
    if isinstance(event, ResponseFailedEvent):
        end = map_error_code(None if response.error is None else response.error.code)
    elif isinstance(event, ResponseIncompleteEvent):
        details = response.incomplete_details
        if details is not None and details.reason == "content_filter":
            end = StreamError(ErrorCode.PROVIDER_CONTENT)
    if response.usage is None:
        return [end]
    return [Usage(response.usage.input_tokens, response.usage.output_tokens), end]


class ChatChunkMapper:
    """Chat Completions chunks => domain events; the usage chunk comes after the last text."""

    def __init__(self) -> None:
        self._finish: str | None = None

    def feed(self, chunk: ChatCompletionChunk) -> list[DomainEvent]:
        events: list[DomainEvent] = []
        for choice in chunk.choices:
            text = choice.delta.content or choice.delta.refusal
            if text:
                events.append(TextDelta(text))
            self._finish = choice.finish_reason or self._finish
        if chunk.usage is not None:
            events.append(Usage(chunk.usage.prompt_tokens, chunk.usage.completion_tokens))
        return events

    def end(self) -> DomainEvent:
        if self._finish is None:
            return StreamError(ErrorCode.PROVIDER_5XX)
        if self._finish == "content_filter":
            return StreamError(ErrorCode.PROVIDER_CONTENT)
        return Done()


def _data_url(image: SanitizedImage) -> str:
    """Accepts nothing but the sanitized type; a RawImage does not pass the type checker."""
    return f"data:{image.mime};base64,{base64.b64encode(image.content).decode('ascii')}"


def _sanitized(turn: Turn) -> list[SanitizedImage]:
    return [image for image in turn.images if isinstance(image, SanitizedImage)]


def _chat_message(turn: Turn) -> ChatCompletionMessageParam:
    if turn.role == "system":
        return ChatCompletionSystemMessageParam(role="system", content=turn.content)
    if turn.role == "assistant":
        return ChatCompletionAssistantMessageParam(role="assistant", content=turn.content)
    if not turn.images:
        return ChatCompletionUserMessageParam(role="user", content=turn.content)
    parts: list[ChatCompletionContentPartParam] = [
        ChatCompletionContentPartTextParam(type="text", text=turn.content)
    ]
    parts += [
        ChatCompletionContentPartImageParam(type="image_url", image_url={"url": _data_url(image)})
        for image in _sanitized(turn)
    ]
    return ChatCompletionUserMessageParam(role="user", content=parts)


def _response_input(turns: Iterable[Turn]) -> list[ResponseInputItemParam]:
    return [
        EasyInputMessageParam(role=turn.role, content=_response_content(turn), type="message")
        for turn in turns
    ]


def _response_content(turn: Turn) -> str | list[ResponseInputContentParam]:
    if not turn.images:
        return turn.content
    parts: list[ResponseInputContentParam] = [
        ResponseInputTextParam(type="input_text", text=turn.content)
    ]
    parts += [
        ResponseInputImageParam(type="input_image", detail="auto", image_url=_data_url(image))
        for image in _sanitized(turn)
    ]
    return parts


class OpenAIProvider:
    def __init__(self, config: OpenAIConfig, http_client: httpx2.AsyncClient | None = None) -> None:
        self._http = http_client or build_http_client(config)
        self._client = AsyncOpenAI(
            api_key=_secret(config.api_key_file),
            base_url=config.base_url,
            http_client=self._http,
            max_retries=0,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        """Every call sends store=false and stream=true; tools are never offered."""
        if not sanitized_only(payload):
            yield StreamError(ErrorCode.PRIVACY_BLOCKED)
            return
        run = self._chat if payload.api_flavor == "chat_completions" else self._responses
        events = run(payload)
        try:
            async for event in events:
                yield event
                if isinstance(event, Done | StreamError):
                    return
        except (APIError, httpx2.HTTPError, ValueError) as exc:
            yield map_exception(exc)
        finally:
            await events.aclose()

    async def _responses(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        upstream: AsyncStream[ResponseStreamEvent] = await self._client.responses.create(
            model=payload.model_id,
            input=_response_input(payload.turns),
            max_output_tokens=payload.max_output_tokens,
            tools=[],
            store=False,
            stream=True,
            timeout=_timeout(reasoning=payload.reasoning),
        )
        try:
            async for raw in upstream:
                for event in map_response_event(raw):
                    yield event
        finally:
            await upstream.close()
        yield StreamError(ErrorCode.PROVIDER_5XX)

    async def _chat(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        """The Chat Completions API rejects an empty tools list, so none is sent (KG-027)."""
        upstream: AsyncStream[ChatCompletionChunk] = await self._client.chat.completions.create(
            model=payload.model_id,
            messages=[_chat_message(turn) for turn in payload.turns],
            max_completion_tokens=payload.max_output_tokens,
            store=False,
            stream=True,
            stream_options={"include_usage": True},
            timeout=_timeout(reasoning=payload.reasoning),
        )
        mapper = ChatChunkMapper()
        try:
            async for chunk in upstream:
                for event in mapper.feed(chunk):
                    yield event
        finally:
            await upstream.close()
        yield mapper.end()
