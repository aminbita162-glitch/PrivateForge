"""Redaction for the request path: every failure of the engine refuses the request (C7)."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import Final, Protocol

from app.core.errors import ApiError
from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import Span
from app.services.privacy.masker import mask
from app.services.privacy.pseudonyms import PseudonymBook

#: The pool waits 2 s for a free worker and gives that one 2 s; this is the second line.
REDACTOR_LIMIT_S: Final = 5.0


class PrivacyError(ApiError):
    """Nothing was stored or sent because the text could not be checked."""

    def __init__(self, code: str = "REDACTOR_UNAVAILABLE") -> None:
        super().__init__(503, code, details={"hint": "LOCAL_ONLY"})


class Analyzer(Protocol):
    """RedactorPool, or the engine itself in tests."""

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]: ...


type Runner = Callable[[Callable[[str], list[Span]], str], Awaitable[list[Span]]]


@dataclass(frozen=True)
class Report:
    """What was replaced: numbers by kind, never a value."""

    counts: Mapping[str, int] = field(default_factory=dict)
    secrets_masked: int = 0

    def __add__(self, other: Report) -> Report:
        counts = Counter(self.counts) + Counter(other.counts)
        return Report(dict(counts), self.secrets_masked + other.secrets_masked)


@dataclass(frozen=True)
class Masked:
    text: str = field(repr=False)
    report: Report


def report_of(spans: Sequence[Span]) -> Report:
    secrets = sum(span.span_class == SpanClass.S for span in spans)
    return Report(dict(Counter(span.kind for span in spans)), secrets)


class Redactor:
    """`run` moves the blocking call off the event loop; tests on a manual clock run inline."""

    def __init__(
        self,
        analyzer: Analyzer,
        pepper: bytes,
        limit_s: float = REDACTOR_LIMIT_S,
        run: Runner = asyncio.to_thread,
    ) -> None:
        self._analyzer = analyzer
        self._pepper = pepper
        self._limit_s = limit_s
        self._run = run

    async def spans(self, text: str, watchlist: Sequence[WatchTerm] = ()) -> list[Span]:
        """Return the findings of a text or raise PrivacyError."""
        found: list[Span] | None = None
        analyze = self._analyzer.analyze
        if watchlist:
            analyze = partial(analyze, watchlist=tuple(watchlist))
        # The error itself is dropped: an exception could carry the text.
        with suppress(Exception):
            async with asyncio.timeout(self._limit_s):
                found = await self._run(analyze, text)
        if found is None:
            raise PrivacyError
        return found

    async def mask_secrets(self, text: str) -> Masked:
        """Ingress boundary (D1): remove class S before anything is stored or logged."""
        if not text:
            return Masked(text, Report())
        spans = [span for span in await self.spans(text) if span.span_class == SpanClass.S]
        return Masked(self.replace(text, spans, PseudonymBook()), report_of(spans))

    def replace(self, text: str, spans: Sequence[Span], book: PseudonymBook) -> str:
        """Replace the findings; class P gets the placeholders of the book."""
        return mask(text, spans, self._pepper, book)
