"""Mock provider: deterministic scripts, no network (Phase 7 D1). Refused in production."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from enum import StrEnum
from typing import Final

from app.core.config import Environment
from app.core.timing import Sleep
from app.services.providers.base import (
    DomainEvent,
    Done,
    ErrorCode,
    Payload,
    StreamError,
    TextDelta,
    Usage,
)


class MockScript(StrEnum):
    PLAIN = "plain"
    SPLIT_PLACEHOLDER = "split_placeholder"
    ERROR_FIRST = "error_first"
    ERROR_MID_STREAM = "error_mid_stream"
    SLOW = "slow"
    LARGE = "large"


PLAIN_DELTAS: Final = ("This ", "is ", "a ", "mock ", "reply", ".")
#: Placeholders cut at every awkward position (input of the Phase 10 writer).
SPLIT_DELTAS: Final = ("Dear <", "PER", "SON_", "1", ">, mail <EMAIL", "_12> or <", "b> 1 < 2")
LARGE_COUNT: Final = 5000
SLOW_DELAY_S: Final = 1.0
MOCK_USAGE: Final = Usage(tokens_in=12, tokens_out=6)

_SCRIPTS: Final[dict[MockScript, tuple[str, ...]]] = {
    MockScript.PLAIN: PLAIN_DELTAS,
    MockScript.SPLIT_PLACEHOLDER: SPLIT_DELTAS,
    MockScript.ERROR_FIRST: (),
    MockScript.ERROR_MID_STREAM: PLAIN_DELTAS[:3],
    MockScript.SLOW: PLAIN_DELTAS,
    MockScript.LARGE: tuple(f"chunk-{index} " for index in range(LARGE_COUNT)),
}

#: Model ids that select a script for one profile; every other id uses the default script.
MODEL_SCRIPTS: Final[dict[str, MockScript]] = {"mock-slow": MockScript.SLOW}


class MockProvider:
    def __init__(
        self, env: Environment, script: MockScript = MockScript.PLAIN, *, sleep: Sleep | None = None
    ) -> None:
        if env == "production":
            msg = "the mock provider is refused in production"
            raise ValueError(msg)
        self.script = script
        self.error = ErrorCode.PROVIDER_5XX
        self._sleep = sleep or asyncio.sleep
        self._record = env == "test"
        #: Outgoing payloads, kept in test mode only.
        self.payloads: list[Payload] = []
        self.calls = 0
        #: Streams that are open right now.
        self.active = 0

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        self.calls += 1
        if self._record:
            self.payloads.append(payload)
        self.active += 1
        script = MODEL_SCRIPTS.get(payload.model_id, self.script)
        try:
            for delta in _SCRIPTS[script]:
                if script is MockScript.SLOW:
                    await self._sleep(SLOW_DELAY_S)
                yield TextDelta(delta)
            if script in (MockScript.ERROR_FIRST, MockScript.ERROR_MID_STREAM):
                yield StreamError(self.error)
                return
            yield MOCK_USAGE
            yield Done()
        finally:
            self.active -= 1
