"""Mock provider scripts, local stub and the retry rules before the first chunk (C6, C12)."""

from __future__ import annotations

import asyncio
import io
from dataclasses import replace

import pytest

from app.core.clock import SystemClock
from app.core.logging import configure_logging
from app.services.providers.base import DomainEvent, Done, ErrorCode, StreamError, TextDelta
from app.services.providers.local import LocalProvider
from app.services.providers.mock import (
    LARGE_COUNT,
    MOCK_USAGE,
    PLAIN_DELTAS,
    SLOW_DELAY_S,
    SPLIT_DELTAS,
    MockProvider,
    MockScript,
)
from app.services.providers.retry import random_jitter, stream_with_retry
from tests.providers.upstream import PAYLOAD
from tests.timing import ManualTime


async def collect(provider: MockProvider | LocalProvider) -> list[DomainEvent]:
    return [event async for event in provider.stream(PAYLOAD)]


async def retried(provider: MockProvider) -> tuple[list[DomainEvent], list[float]]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    stream = stream_with_retry(provider, PAYLOAD, sleep=sleep, jitter=lambda: 0.0)
    return [event async for event in stream], waits


async def test_scripts() -> None:
    mock = MockProvider("test")
    assert await collect(mock) == [*map(TextDelta, PLAIN_DELTAS), MOCK_USAGE, Done()]
    mock.script = MockScript.SPLIT_PLACEHOLDER
    assert (await collect(mock))[: len(SPLIT_DELTAS)] == [*map(TextDelta, SPLIT_DELTAS)]
    mock.script = MockScript.LARGE
    assert len(await collect(mock)) == LARGE_COUNT + 2
    assert (mock.calls, mock.active, mock.payloads) == (3, 0, [PAYLOAD] * 3)


async def test_slow_script_waits_between_chunks() -> None:
    time = ManualTime()
    mock = MockProvider("test", MockScript.SLOW, sleep=time.sleep)
    task = asyncio.create_task(collect(mock))
    await time.pass_time(2)
    assert not task.done()
    await time.pass_time(5)
    assert len(await task) == len(PLAIN_DELTAS) + 2


async def test_model_id_selects_the_slow_script() -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    mock = MockProvider("test", sleep=sleep)
    slow = replace(PAYLOAD, model_id="mock-slow")
    assert len([event async for event in mock.stream(slow)]) == len(PLAIN_DELTAS) + 2
    assert waits == [SLOW_DELAY_S] * len(PLAIN_DELTAS)
    await collect(mock)
    assert len(waits) == len(PLAIN_DELTAS)


async def test_payloads_are_recorded_in_test_mode_only() -> None:
    mock = MockProvider("development")
    await collect(mock)
    assert (mock.calls, mock.payloads) == (1, [])


def test_mock_is_refused_in_production() -> None:
    with pytest.raises(ValueError, match="refused in production"):
        MockProvider("production")


async def test_local_stub_is_unavailable() -> None:
    [event] = await collect(LocalProvider())
    assert event == StreamError(ErrorCode.PROVIDER_UNAVAILABLE)
    assert not event.retriable


@pytest.mark.parametrize(
    ("code", "waits"),
    [
        (ErrorCode.PROVIDER_5XX, [0.5, 1.5]),
        (ErrorCode.PROVIDER_RATE_LIMIT, [0.5, 1.5]),
        (ErrorCode.PROVIDER_TIMEOUT, [0.5]),
        (ErrorCode.PROVIDER_AUTH, []),
        (ErrorCode.PROVIDER_CONTENT, []),
        (ErrorCode.NETWORK_BLOCKED, []),
    ],
)
async def test_retries_before_the_first_chunk(code: ErrorCode, waits: list[float]) -> None:
    logs = io.StringIO()
    configure_logging(stream=logs, clock=SystemClock())
    mock = MockProvider("test", MockScript.ERROR_FIRST)
    mock.error = code
    assert await retried(mock) == ([StreamError(code)], waits)
    assert mock.calls == len(waits) + 1
    assert ("provider.auth_failed" in logs.getvalue()) is (code is ErrorCode.PROVIDER_AUTH)


async def test_no_retry_after_the_first_chunk() -> None:
    mock = MockProvider("test", MockScript.ERROR_MID_STREAM)
    events, waits = await retried(mock)
    assert events == [*map(TextDelta, PLAIN_DELTAS[:3]), StreamError(ErrorCode.PROVIDER_5XX)]
    assert (waits, mock.calls) == ([], 1)


async def test_recovery_and_jitter_bounds() -> None:
    mock = MockProvider("test", MockScript.ERROR_FIRST)
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        mock.script = MockScript.PLAIN

    stream = stream_with_retry(mock, PAYLOAD, sleep=sleep, jitter=random_jitter)
    events = [event async for event in stream]
    assert events[-1] == Done()
    assert 0.5 <= waits[0] < 0.6
