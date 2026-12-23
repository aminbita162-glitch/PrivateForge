"""Run all detectors on one text and resolve their findings to final spans."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.services.privacy.coding_profile import (
    FENCE_BASE64_THRESHOLD,
    FENCE_HEX_THRESHOLD,
    Profile,
    allowed_ranges,
    fenced_ranges,
)
from app.services.privacy.detectors.base import Detection, Detector, SpanClass
from app.services.privacy.detectors.context_cues import ContextCueDetector
from app.services.privacy.detectors.entropy import EntropyDetector
from app.services.privacy.detectors.persian import PersianDetector
from app.services.privacy.detectors.signatures import SignatureDetector
from app.services.privacy.detectors.watchlist import WatchlistDetector, WatchTerm
from app.services.privacy.normalize import NormalizedText, normalize
from app.services.privacy.ruleset import RuleSet

PII_KINDS: Final = (
    "PERSON", "EMAIL", "PHONE", "ADDR", "NID", "CARD", "IBAN", "IP", "HOST", "ORG", "CUSTOM",
)  # fmt: skip
_INTERNAL_KINDS: Final = frozenset({"IP", "HOST"})
# On equal spans a specific signature names the secret, not a generic layer.
_GENERIC_KINDS: Final = {"password": 1, "token": 1, "high_entropy": 2}
_EDGE: Final = " \t\r\n"


@dataclass(frozen=True, slots=True)
class Span:
    """A final finding in original offsets; the value never appears in its repr."""

    start: int
    end: int
    kind: str
    span_class: SpanClass
    value: str = field(repr=False)


def _inside(item: Detection, ranges: Iterable[tuple[int, int]]) -> bool:
    return any(start <= item.start and item.end <= end for start, end in ranges)


def _overlaps(item: Detection, ranges: Iterable[tuple[int, int]]) -> bool:
    return any(item.start < end and start < item.end for start, end in ranges)


def _free_pieces(start: int, end: int, taken: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return the parts of a range that no earlier span covers."""
    pieces: list[tuple[int, int]] = []
    position = start
    for left, right in sorted(taken):
        if right <= position or left >= end:
            continue
        if left > position:
            pieces.append((position, left))
        position = max(position, right)
    if position < end:
        pieces.append((position, end))
    return pieces


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start] in _EDGE:
        start += 1
    while end > start and text[end - 1] in _EDGE:
        end -= 1
    return start, end


def resolve(
    original: str, spans: Iterable[Span], protected: Iterable[tuple[int, int]] = ()
) -> list[Span]:
    """Resolve overlaps: secrets before PII, then the longer span.

    The part of a weaker span that no stronger span covers stays masked as its own
    span, so an overlap can never expose the tail of a finding.
    """
    ranked = sorted(
        spans,
        key=lambda item: (
            item.span_class != SpanClass.S,
            item.start - item.end,
            item.start,
            _GENERIC_KINDS.get(item.kind, 0),
            item.kind,
            item.value,
        ),
    )
    taken = list(protected)
    result: list[Span] = []
    for item in ranked:
        for piece in _free_pieces(item.start, item.end, taken):
            start, end = _trim(original, *piece)
            if start == end:
                continue
            if item.kind == "EMAIL" and original[start] == "@":
                continue  # the host of URL credentials, not the rest of an address
            whole = (start, end) == (item.start, item.end)
            value = item.value if whole else normalize(original[start:end]).text
            result.append(Span(start, end, item.kind, item.span_class, value))
            taken.append((start, end))
    return sorted(result, key=lambda item: item.start)


class PrivacyEngine:
    """All detection layers behind one call."""

    def __init__(self, ruleset: RuleSet, ner: Detector | None = None) -> None:
        self._layers: list[Detector] = [
            SignatureDetector(ruleset),
            PersianDetector(ruleset),
            ContextCueDetector(ruleset),
        ]
        if ner is not None:
            self._layers.append(ner)
        self._entropy = EntropyDetector()
        self._fence_entropy = EntropyDetector(FENCE_BASE64_THRESHOLD, FENCE_HEX_THRESHOLD)
        kinds = sorted({item.rule.kind for item in ruleset.of_class("S")} | {"high_entropy"})
        self._protected = re.compile(
            rf"\[SECRET:(?:{'|'.join(kinds)}):[0-9a-f]{{4}}\]|<(?:{'|'.join(PII_KINDS)})_[0-9]{{1,6}}>"
        )

    def _random_tokens(self, view: NormalizedText, profile: Profile) -> list[Detection]:
        found = self._entropy.detect(view)
        if not profile.coding:
            return found
        allowed = list(allowed_ranges(view))
        fences = list(fenced_ranges(view))
        strict = set(self._fence_entropy.detect(view))
        return [
            item
            for item in found
            if not _overlaps(item, allowed) and (item in strict or not _inside(item, fences))
        ]

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        """Return the final spans of a text in original offsets."""
        settings = profile or Profile()
        view = normalize(text)
        found = [item for layer in self._layers for item in layer.detect(view)]
        found += self._random_tokens(view, settings)
        if not settings.mask_internal_hosts:
            found = [item for item in found if item.kind not in _INTERNAL_KINDS]
        found += WatchlistDetector(watchlist).detect(view)
        spans = [
            Span(*view.original_span(item.start, item.end), item.kind, item.span_class, item.value)
            for item in found
        ]
        return resolve(text, spans, [match.span() for match in self._protected.finditer(text)])
