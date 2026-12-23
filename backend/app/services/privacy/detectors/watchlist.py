"""Layer L4: terms and patterns the owner always wants replaced."""

from collections.abc import Iterable
from dataclasses import dataclass

import regex

from app.services.privacy.detectors.base import MATCH_TIMEOUT_SECONDS, Detection, SpanClass
from app.services.privacy.normalize import NormalizedText, normalize


@dataclass(frozen=True, slots=True)
class WatchTerm:
    """One watchlist entry: a literal term or a regular expression."""

    text: str
    is_regex: bool = False


def _compile(term: WatchTerm) -> regex.Pattern[str]:
    literal = normalize(term.text).skeleton
    if not literal.strip():
        message = "empty watchlist term"
        raise ValueError(message)
    source = term.text if term.is_regex else regex.escape(literal)
    try:
        return regex.compile(source, regex.IGNORECASE)
    except regex.error as error:
        message = "invalid watchlist pattern"
        raise ValueError(message) from error


class WatchlistDetector:
    """Match the owner's watchlist on the skeleton view."""

    def __init__(self, terms: Iterable[WatchTerm]) -> None:
        self._patterns = tuple(_compile(term) for term in terms)

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return every watchlist match; a slow pattern raises TimeoutError."""
        return [
            Detection(
                start=match.start(),
                end=match.end(),
                kind="CUSTOM",
                span_class=SpanClass.P,
                detector="watchlist",
                value=view.text[match.start() : match.end()],
            )
            for pattern in self._patterns
            for match in pattern.finditer(view.skeleton, timeout=MATCH_TIMEOUT_SECONDS)
            if match.end() > match.start()
        ]
