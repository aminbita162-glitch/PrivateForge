"""Shadow Redactor lite (C7.5, ADR-021): compares a candidate ruleset in the background.

It never takes part in a decision, never stores or logs text, and gives up its work under
load. The result is a difference of counts and a keyed fingerprint of the text. Nothing
creates an evaluator by default: it is off until a candidate ruleset is passed in.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Final

import structlog

from app.services.privacy.engine import Span
from app.services.privacy.normalize import normalize
from app.services.privacy.redaction import Analyzer

#: Evaluations at the same time; everything beyond is dropped.
MAX_PENDING: Final = 1

log = structlog.get_logger("app.privacy.shadow")


@dataclass(frozen=True)
class ShadowResult:
    """Metrics only."""

    fingerprint: str
    #: Candidate minus active, by kind; kinds without a difference are left out.
    differences: Mapping[str, int]


def log_result(result: ShadowResult) -> None:
    log.info("privacy.shadow", fingerprint=result.fingerprint, differences=dict(result.differences))


class ShadowEvaluator:
    def __init__(
        self,
        candidate: Analyzer,
        key: bytes,
        emit: Callable[[ShadowResult], None] = log_result,
        max_pending: int = MAX_PENDING,
    ) -> None:
        self._candidate = candidate
        self._key = key
        self._emit = emit
        self._max_pending = max_pending
        self._tasks: set[asyncio.Task[None]] = set()
        self.dropped = 0

    def submit(self, text: str, active: Sequence[Span]) -> bool:
        """Start an evaluation and return at once; False when it was dropped."""
        if len(self._tasks) >= self._max_pending:
            self.dropped += 1
            return False
        counts = Counter(span.kind for span in active)
        task = asyncio.create_task(self._evaluate(normalize(text).text, counts))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _evaluate(self, text: str, active: Counter[str]) -> None:
        # A failing candidate is no event of the request; its error could carry the text.
        with suppress(Exception):
            spans = await asyncio.to_thread(self._candidate.analyze, text)
            found = Counter(span.kind for span in spans)
            found.subtract(active)
            digest = hmac.new(self._key, text.encode("utf-8"), hashlib.sha256).hexdigest()
            differences = {kind: n for kind, n in sorted(found.items()) if n}
            self._emit(ShadowResult(digest, differences))
