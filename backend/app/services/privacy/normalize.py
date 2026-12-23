"""Text normalization for matching, with an offset map back to the original.

Detectors match on normalized views, but masking always edits the original text.
Every normalized character therefore remembers the original range it came from.

Three views share one offset map because the folds after NFKC are one to one:

* ``text``      NFKC, ASCII digits, unified ya/kaf, no invisible characters
* ``skeleton``  ``text`` with cross-script lookalikes folded to ASCII
* ``numeric``   ``skeleton`` with O/0, l/I/1, S/5 and B/8 folded in digit-dominated runs
"""

import re
import unicodedata
from dataclasses import dataclass

# Format characters (category Cf) that are visible and must not be dropped.
_VISIBLE_FORMAT = frozenset(
    {
        *range(0x0600, 0x0606),
        0x06DD,
        0x070F,
        0x0890,
        0x0891,
        0x08E2,
        0x110BD,
        0x110CD,
    }
)

# Invisible characters whose category is not Cf.
_INVISIBLE_EXTRA = frozenset(
    {
        0x034F,
        0x115F,
        0x1160,
        0x17B4,
        0x17B5,
        *range(0x180B, 0x180E),
        0x180F,
        0x3164,
        *range(0xFE00, 0xFE10),
        0xFFA0,
        *range(0xE0100, 0xE01F0),
    }
)

_YA_KAF = {
    "\u064a": "\u06cc",
    "\u0649": "\u06cc",
    "\u0643": "\u06a9",
}

_CONFUSABLES = str.maketrans(
    {
        # Cyrillic lowercase
        "\u0430": "a",
        "\u0435": "e",
        "\u043a": "k",
        "\u043e": "o",
        "\u0440": "p",
        "\u0441": "c",
        "\u0443": "y",
        "\u0445": "x",
        "\u0455": "s",
        "\u0456": "i",
        "\u0458": "j",
        "\u04bb": "h",
        "\u04cf": "l",
        "\u0501": "d",
        "\u051b": "q",
        "\u051d": "w",
        # Cyrillic uppercase
        "\u0405": "S",
        "\u0406": "I",
        "\u0408": "J",
        "\u0410": "A",
        "\u0412": "B",
        "\u0415": "E",
        "\u041a": "K",
        "\u041c": "M",
        "\u041d": "H",
        "\u041e": "O",
        "\u0420": "P",
        "\u0421": "C",
        "\u0422": "T",
        "\u0423": "Y",
        "\u0425": "X",
        "\u04c0": "I",
        "\u050c": "G",
        "\u051a": "Q",
        "\u051c": "W",
        # Greek
        "\u0391": "A",
        "\u0392": "B",
        "\u0395": "E",
        "\u0396": "Z",
        "\u0397": "H",
        "\u0399": "I",
        "\u039a": "K",
        "\u039c": "M",
        "\u039d": "N",
        "\u039f": "O",
        "\u03a1": "P",
        "\u03a4": "T",
        "\u03a5": "Y",
        "\u03a7": "X",
        "\u03b1": "a",
        "\u03b9": "i",
        "\u03ba": "k",
        "\u03bd": "v",
        "\u03bf": "o",
        "\u03c1": "p",
        # Latin lookalikes
        "\u0131": "i",
        "\u0251": "a",
        "\u0261": "g",
        # Punctuation used inside tokens
        "\u2010": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2044": "/",
        "\u2215": "/",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)

_DIGIT_LOOKALIKES = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "S": "5", "B": "8"})
_DIGIT_RUN = re.compile(r"(?<![A-Za-z0-9])[0-9OolISB](?:[ -]?[0-9OolISB]){5,}(?![A-Za-z0-9])")
_MIN_DIGIT_SHARE = 0.5


@dataclass(frozen=True, slots=True)
class NormalizedText:
    """Normalized views of one text and the map back to its original offsets."""

    original: str
    text: str
    skeleton: str
    numeric: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def original_span(self, start: int, end: int) -> tuple[int, int]:
        """Map a non-empty span of a normalized view to the original text."""
        if not 0 <= start < end <= len(self.text):
            message = "span is empty or outside the normalized text"
            raise ValueError(message)
        return self.starts[start], self.ends[end - 1]


def is_invisible(char: str) -> bool:
    """Tell whether a character is dropped before matching."""
    code = ord(char)
    if code in _INVISIBLE_EXTRA:
        return True
    return unicodedata.category(char) == "Cf" and code not in _VISIBLE_FORMAT


def _fold_char(char: str) -> str:
    digit = unicodedata.decimal(char, None)
    if digit is not None:
        return str(digit)
    return _YA_KAF.get(char, char)


def _fold_digit_run(match: re.Match[str]) -> str:
    run = match.group()
    symbols = [char for char in run if char not in " -"]
    digits = sum(char.isdigit() for char in symbols)
    if digits < len(symbols) * _MIN_DIGIT_SHARE:
        return run
    return run.translate(_DIGIT_LOOKALIKES)


def _clusters(original: str) -> list[tuple[str, int, int]]:
    """Group each visible character with the combining marks that follow it."""
    clusters: list[tuple[str, int, int]] = []
    for index, char in enumerate(original):
        if is_invisible(char):
            continue
        if clusters and unicodedata.combining(char):
            text, start, _ = clusters[-1]
            clusters[-1] = (text + char, start, index + 1)
        else:
            clusters.append((char, index, index + 1))
    return clusters


def normalize(original: str) -> NormalizedText:
    """Build the matching views of a text and their shared offset map."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for cluster, start, end in _clusters(original):
        for char in unicodedata.normalize("NFKC", cluster):
            if is_invisible(char):
                continue
            chars.append(_fold_char(char))
            starts.append(start)
            ends.append(end)
    text = "".join(chars)
    skeleton = text.translate(_CONFUSABLES)
    return NormalizedText(
        original=original,
        text=text,
        skeleton=skeleton,
        numeric=_DIGIT_RUN.sub(_fold_digit_run, skeleton),
        starts=tuple(starts),
        ends=tuple(ends),
    )
