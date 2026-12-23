"""What must disappear from an image, decided from its OCR readings (C8 steps 4 to 6).

The redactor runs over every reading on its own, and the union of all findings is blacked
out: a value that one engine misreads is still covered when another reading shows it. On top
of the findings, everything that looks like a secret and was read badly is treated as one.
Boxes are filled with black, because a blur can be reversed.
"""

from __future__ import annotations

import io
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from PIL import Image, ImageDraw

from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.engine import Span, resolve

Point = tuple[float, float]
Polygon = tuple[Point, ...]
FindSpans = Callable[[str], Awaitable[list[Span]]]

#: C8 step 5: below this mean the image is UNRELIABLE, below that a candidate is hidden.
MIN_MEAN_CONFIDENCE: Final = 55.0
MIN_WORD_CONFIDENCE: Final = 70.0
CANDIDATE_LENGTH: Final = 8
#: From this length a random-looking token is hidden however well it was read: signatures
#: and thresholds of the text rules expect exact characters, which OCR does not promise.
STRONG_LENGTH: Final = 12
STRONG_CLASSES: Final = 3
LONG_NUMBER: Final = 8
_CLASSES: Final = (
    re.compile(r"[a-z]"),
    re.compile(r"[A-Z]"),
    re.compile(r"[0-9]"),
    re.compile(r"[^\w\s]"),
)
_HEX: Final = re.compile(r"[0-9a-fA-F]{12,}")
_RTL: Final = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")
_TOKEN: Final = re.compile(r"\S+")
SUSPICIOUS: Final = "high_entropy"
#: Margin around a box, as a share of the text height.
_PADDING: Final = 0.25


@dataclass(frozen=True)
class Word:
    text: str = field(repr=False)
    polygon: Polygon
    confidence: float
    line: int


@dataclass(frozen=True)
class Reading:
    engine: str
    view: str
    failed: bool
    words: tuple[Word, ...] = field(repr=False)

    def mean(self) -> float:
        """Mean confidence, weighted by length: many one-letter specks must not decide."""
        size = sum(len(word.text) for word in self.words)
        total = sum(word.confidence * len(word.text) for word in self.words)
        return total / size if size else 0.0


@dataclass(frozen=True)
class Assessment:
    #: False: the image is UNRELIABLE and must not leave, whatever the user decides.
    reliable: bool
    #: Text of the best reading with its findings; masked before it is stored.
    text: str = field(repr=False)
    spans: tuple[Span, ...] = field(repr=False)
    areas: tuple[Polygon, ...]
    #: Hidden areas by kind; shown on the approval screen.
    counts: Mapping[str, int]


def parse_readings(rows: object) -> list[Reading]:
    """The sandbox output is data from an untrusted process: every field is checked."""
    if not isinstance(rows, list):
        raise TypeError
    return [_reading(row) for row in rows]


def _reading(row: object) -> Reading:
    if not isinstance(row, dict) or not isinstance(row["words"], list):
        raise TypeError
    words = [_word(item) for item in row["words"]]
    words.sort(key=lambda word: word.line)
    return Reading(str(row["engine"]), str(row["view"]), bool(row["failed"]), tuple(words))


def _word(item: object) -> Word:
    if not isinstance(item, dict):
        raise TypeError
    polygon = tuple((float(x), float(y)) for x, y in item["polygon"])
    if len(polygon) != 4 or not all(math.isfinite(v) for point in polygon for v in point):  # noqa: PLR2004
        raise ValueError
    return Word(str(item["text"]), polygon, float(item["confidence"]), int(item["line"]))


def is_reliable(readings: Sequence[Reading]) -> bool:
    """Every engine must have read the image well in at least one of its views."""
    if not readings or any(reading.failed for reading in readings):
        return False
    best: dict[str, float] = {}
    for reading in readings:
        best[reading.engine] = max(best.get(reading.engine, 0.0), reading.mean())
    return min(best.values()) >= MIN_MEAN_CONFIDENCE


def is_candidate(token: str, confidence: float) -> bool:
    """High-entropy, serial or long-number shape (C8 step 5)."""
    digits = sum(char.isdigit() for char in token)
    classes = sum(bool(pattern.search(token)) for pattern in _CLASSES)
    if digits >= LONG_NUMBER or _HEX.search(token):
        return True
    if len(token) >= STRONG_LENGTH and classes >= STRONG_CLASSES and digits:
        return True
    badly_read = confidence < MIN_WORD_CONFIDENCE and len(token) >= CANDIDATE_LENGTH
    return badly_read and (classes > 1 or digits > 0)


async def assess(readings: Sequence[Reading], find: FindSpans) -> Assessment:
    """Run the redactor over every reading and collect what has to be hidden."""
    areas: list[Polygon] = []
    counts: Counter[str] = Counter()
    best: tuple[float, str, list[Span]] = (-1.0, "", [])
    for reading in readings:
        text, places = _layout(reading.words)
        spans = await find(text)
        spans = resolve(text, [*spans, *_suspicious(text, places)])
        kinds: Counter[str] = Counter()
        for span in spans:
            kinds[span.kind] += 1
            areas += [
                part
                for start, end, word in places
                if span.start < end and start < span.end
                for part in [_part(word, span.start - start, span.end - start)]
            ]
        counts |= kinds
        score = reading.mean() * math.log1p(len(text))
        if score > best[0]:
            best = (score, text, spans)
    return Assessment(is_reliable(readings), best[1], tuple(best[2]), tuple(areas), dict(counts))


def _layout(words: Sequence[Word]) -> tuple[str, list[tuple[int, int, Word]]]:
    """Text of a reading, and where each word is in it."""
    text = ""
    places: list[tuple[int, int, Word]] = []
    line = None
    for word in words:
        if text:
            text += " " if word.line == line else "\n"
        places.append((len(text), len(text) + len(word.text), word))
        text += word.text
        line = word.line
    return text, places


def _suspicious(text: str, places: Sequence[tuple[int, int, Word]]) -> list[Span]:
    found: list[Span] = []
    for start, _, word in places:
        for match in _TOKEN.finditer(word.text):
            if is_candidate(match.group(), word.confidence):
                left, right = start + match.start(), start + match.end()
                found.append(Span(left, right, SUSPICIOUS, SpanClass.S, text[left:right]))
    return found


def _part(word: Word, start: int, end: int) -> Polygon:
    """The piece of a word box that holds the characters [start, end).

    Engine 2 returns whole lines. The position is an estimate from the character count, so a
    margin of two characters is added; in a line with right-to-left text the order on the
    screen differs from the order in the string, and the whole line is hidden.
    """
    size = len(word.text)
    left, right = 0.0, 1.0
    if not _RTL.search(word.text):
        left = max(0.0, (start - 2) / size)
        right = min(1.0, (end + 2) / size)
    top_left, top_right, bottom_right, bottom_left = word.polygon

    def between(a: Point, b: Point, share: float) -> Point:
        return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share

    return _padded(
        (
            between(top_left, top_right, left),
            between(top_left, top_right, right),
            between(bottom_left, bottom_right, right),
            between(bottom_left, bottom_right, left),
        )
    )


def _padded(polygon: Polygon) -> Polygon:
    """Move every corner away from the middle by a share of the text height."""
    top_left, top_right, bottom_right, bottom_left = polygon
    height = math.dist(top_left, bottom_left)
    pad = max(2.0, height * _PADDING)
    width = math.dist(top_left, top_right) or 1.0
    along = ((top_right[0] - top_left[0]) / width * pad, (top_right[1] - top_left[1]) / width * pad)
    across = (-along[1], along[0])
    return (
        (top_left[0] - along[0] - across[0], top_left[1] - along[1] - across[1]),
        (top_right[0] + along[0] - across[0], top_right[1] + along[1] - across[1]),
        (bottom_right[0] + along[0] + across[0], bottom_right[1] + along[1] + across[1]),
        (bottom_left[0] - along[0] + across[0], bottom_left[1] - along[1] + across[1]),
    )


def sanitized_png(pixels: bytes, size: tuple[int, int], areas: Sequence[Polygon]) -> bytes:
    """A new PNG with every area filled with black; it holds pixels and nothing else."""
    image = Image.frombytes("RGB", size, pixels)
    artist = ImageDraw.Draw(image)
    for area in areas:
        artist.polygon(area, fill=(0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
