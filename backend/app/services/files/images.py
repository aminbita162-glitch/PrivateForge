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

CORNERS: Final = 4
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
#: Keys of capitals and digits have a fixed length (AWS: 20). One character lost by the OCR
#: breaks their rule, and a key without digits has too few classes for the test above.
_CAPITALS: Final = re.compile(r"[A-Z0-9]{16,}")
#: A password needs no digit. Two shapes that words and names in code do not have: a symbol
#: between letters, and letters that change their case at least once in every CASE_RUN.
_INNER_SYMBOL: Final = re.compile(r"[^\W_][!#$%^&*+=?~|]+[^\W_]")
_LETTERS: Final = re.compile(r"[A-Za-z]{12,}")
_CASE_CHANGE: Final = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[a-z])")
CASE_RUN: Final = 3
_RTL: Final = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")
_TOKEN: Final = re.compile(r"\S+")
#: Credentials in an address. OCR breaks the text apart and misreads the "@", so everything
#: from the scheme before "//name:" to the end of the line is hidden, unless a port stands there.
_URL_LOGIN: Final = re.compile(
    r"[^\n]{0,12}/ ?/ ?[^\s/:@]{1,64} ?: ?(?!\d{1,5}(?:[/?#\s]|$))\S[^\n]*", re.MULTILINE
)
URL_LOGIN: Final = "url_credentials"
SUSPICIOUS: Final = "high_entropy"
#: The number of characters of a badly read word is not known, but its width is: from this
#: many text heights on it can hold CANDIDATE_LENGTH characters.
_WIDE: Final = 3.5
#: A badly read word may also end too early; its box grows by this many text heights.
_LOOSE: Final = 2.5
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
    if len(polygon) != CORNERS or not all(math.isfinite(v) for point in polygon for v in point):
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
    if digits >= LONG_NUMBER or _HEX.search(token) or _CAPITALS.search(token):
        return True
    mixed = len(token) >= STRONG_LENGTH and classes >= STRONG_CLASSES
    if mixed and (digits or _INNER_SYMBOL.search(token)):
        return True
    if any(_is_scrambled(run) for run in _LETTERS.findall(token)):
        return True
    badly_read = confidence < MIN_WORD_CONFIDENCE and len(token) >= CANDIDATE_LENGTH
    return badly_read and (classes > 1 or digits > 0)


def _is_scrambled(letters: str) -> bool:
    return len(_CASE_CHANGE.findall(letters)) * CASE_RUN >= len(letters)


async def assess(readings: Sequence[Reading], find: FindSpans) -> Assessment:
    """Run the redactor over every reading and collect what has to be hidden."""
    areas: list[Polygon] = []
    counts: Counter[str] = Counter()
    # Engine 2 cannot read Persian, so a line counts as right-to-left when any reading says so.
    rtl = [
        _middle(word.polygon) for item in readings for word in item.words if _RTL.search(word.text)
    ]
    best: tuple[float, str, list[Span]] = (-1.0, "", [])
    for reading in readings:
        text, places = _layout(reading.words)
        # What the other readings read well at the same place (C8: union of both engines).
        known = [
            word.polygon
            for other in readings
            if other is not reading
            for word in other.words
            if word.confidence >= MIN_WORD_CONFIDENCE
        ]
        spans = await find(text)
        spans = resolve(text, [*spans, *_suspicious(text, places, known)])
        spans = resolve(text, [*spans, *_rests(text, places, spans)])
        kinds: Counter[str] = Counter()
        for span in spans:
            kinds[span.kind] += 1
            held = [item for item in places if span.start < item[1] and item[0] < span.end]
            # Where one piece was read badly, the edges of all of them are uncertain.
            badly_read = min(word.confidence for *_, word in held) < MIN_WORD_CONFIDENCE
            margin = _LOOSE if badly_read else _PADDING
            areas += [
                _padded(_part(word, span.start - start, span.end - start, rtl), margin)
                for start, _, word in held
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


def _is_wide(word: Word, characters: int) -> bool:
    top_left, top_right, _, bottom_left = word.polygon
    width = math.dist(top_left, top_right) * characters / len(word.text)
    return width >= _WIDE * math.dist(top_left, bottom_left)


def _suspicious(
    text: str, places: Sequence[tuple[int, int, Word]], known: Sequence[Polygon]
) -> list[Span]:
    """Pieces that look like a secret, and pieces that no reading could read."""
    found = [
        Span(match.start(), match.end(), URL_LOGIN, SpanClass.S, match.group())
        for match in _URL_LOGIN.finditer(text)
    ]
    begins = {id(word): start for start, _, word in places}
    tokens = _tokens(places)
    for index, (start, end, word) in enumerate(tokens):
        badly_read = word.confidence < MIN_WORD_CONFIDENCE
        begin = begins[id(word)]
        unread = badly_read and (
            _is_wide(word, end - start)
            or not _is_known(_piece(word, start - begin, end - begin), known)
        )
        if not unread and not is_candidate(text[start:end], word.confidence):
            continue
        left = right = index
        if badly_read:
            # One secret may have been read as several words: its fragments go with it.
            while left > 0 and _is_fragment(text, tokens[left - 1], word.line):
                left -= 1
            while right + 1 < len(tokens) and _is_fragment(text, tokens[right + 1], word.line):
                right += 1
        first, last = tokens[left][0], tokens[right][1]
        found.append(Span(first, last, SUSPICIOUS, SpanClass.S, text[first:last]))
    return found


def _tokens(places: Sequence[tuple[int, int, Word]]) -> list[tuple[int, int, Word]]:
    return [
        (start + match.start(), start + match.end(), word)
        for start, _, word in places
        for match in _TOKEN.finditer(word.text)
    ]


def _rests(text: str, places: Sequence[tuple[int, int, Word]], spans: Sequence[Span]) -> list[Span]:
    """What is left of a secret in which the OCR saw a blank: the pieces next to it."""
    tokens = _tokens(places)
    found: list[tuple[int, int]] = []
    for span in spans:
        if span.span_class is not SpanClass.S:
            continue
        held = [
            i for i, (start, end, _) in enumerate(tokens) if span.start < end and start < span.end
        ]
        if not held:
            continue
        first, last = held[0], held[-1]
        found.append((span.end, tokens[last][1]))
        line = tokens[last][2].line
        for index in range(last + 1, len(tokens)):
            if not _is_fragment(text, tokens[index], line):
                break
            found.append(tokens[index][:2])
        line = tokens[first][2].line
        for index in range(first - 1, -1, -1):
            if not _is_fragment(text, tokens[index], line):
                break
            found.append(tokens[index][:2])
    return [
        Span(start, end, SUSPICIOUS, SpanClass.S, text[start:end])
        for start, end in sorted(set(found))
        if start < end
    ]


def _is_fragment(text: str, token: tuple[int, int, Word], line: int) -> bool:
    """A piece on the same line that is not a plain word."""
    start, end, word = token
    piece = text[start:end]
    mixed = sum(bool(pattern.search(piece)) for pattern in _CLASSES) > 1
    return word.line == line and (mixed or any(char.isdigit() for char in piece))


def _middle(polygon: Polygon) -> Point:
    return sum(x for x, _ in polygon) / CORNERS, sum(y for _, y in polygon) / CORNERS


def _is_known(piece: Polygon, known: Sequence[Polygon]) -> bool:
    middle = _middle(piece)
    return any(_holds(polygon, middle) for polygon in known)


def _holds(polygon: Polygon, point: Point) -> bool:
    """Whether a point is inside a box, which may be rotated: the same side of every edge."""
    sides = [
        (bx - ax) * (point[1] - ay) - (by - ay) * (point[0] - ax)
        for (ax, ay), (bx, by) in zip(polygon, (*polygon[1:], polygon[0]), strict=True)
    ]
    return all(side >= 0 for side in sides) or all(side <= 0 for side in sides)


def _part(word: Word, start: int, end: int, rtl: Sequence[Point]) -> Polygon:
    """The piece of a word box that has to be hidden for the characters [start, end).

    Engine 2 returns whole lines. The position is an estimate from the character count, so a
    margin of two characters is added; in a line with right-to-left text the order on the
    screen differs from the order in the string, and the whole line is hidden.
    """
    if _RTL.search(word.text) or any(_holds(word.polygon, point) for point in rtl):
        return word.polygon
    return _piece(word, start - 2, end + 2)


def _piece(word: Word, start: int, end: int) -> Polygon:
    """Where the characters [start, end) are, if all of them have the same width."""
    size = len(word.text)
    left, right = min(max(0.0, start / size), 1.0), min(max(0.0, end / size), 1.0)
    top_left, top_right, bottom_right, bottom_left = word.polygon

    def between(a: Point, b: Point, share: float) -> Point:
        return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share

    return (
        between(top_left, top_right, left),
        between(top_left, top_right, right),
        between(bottom_left, bottom_right, right),
        between(bottom_left, bottom_right, left),
    )


def _padded(polygon: Polygon, sideways: float) -> Polygon:
    """Move every corner away from the middle by shares of the text height."""
    top_left, top_right, bottom_right, bottom_left = polygon
    height = math.dist(top_left, bottom_left)
    pad = max(2.0, height * _PADDING)
    width = math.dist(top_left, top_right) or 1.0
    unit = ((top_right[0] - top_left[0]) / width, (top_right[1] - top_left[1]) / width)
    reach = max(pad, height * sideways)
    along = (unit[0] * reach, unit[1] * reach)
    across = (-unit[1] * pad, unit[0] * pad)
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
