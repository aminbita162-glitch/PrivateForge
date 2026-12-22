"""Automatic retry before the first chunk (C6, C12): backoff 0.5 s and 1.5 s with jitter."""

from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import Final

import structlog

from app.core.timing import Sleep
from app.services.providers.base import (
    MAX_RETRIES,
    DomainEvent,
    ErrorCode,
    Payload,
    Provider,
    StreamError,
    TextDelta,
)

BACKOFF_S: Final = (0.5, 1.5)
#: Up to this share is added to a backoff, so parallel streams do not retry together.
JITTER: Final = 0.2

log = structlog.get_logger("app.providers")


def random_jitter() -> float:
    """Uniform value in [0, 1)."""
    return secrets.randbelow(1000) / 1000


async def stream_with_retry(
    provider: Provider, payload: Payload, *, sleep: Sleep, jitter: Callable[[], float]
) -> AsyncGenerator[DomainEvent]:
    """Events of the first attempt that delivers text, or the final error."""
    attempt = 0
    started = False
    while True:
        failure: StreamError | None = None
        async with aclosing(provider.stream(payload)) as events:
            async for event in events:
                if isinstance(event, StreamError):
                    failure = event
                    break
                started = started or isinstance(event, TextDelta)
                yield event
        if failure is None:
            return
        if failure.code is ErrorCode.PROVIDER_AUTH:
            log.critical("provider.auth_failed", code=failure.code.value)
        if started or attempt >= MAX_RETRIES.get(failure.code, 0):
            log.warning("provider.failed", code=failure.code.value, attempts=attempt + 1)
            yield failure
            return
        await sleep(BACKOFF_S[attempt] * (1 + JITTER * jitter()))
        attempt += 1
