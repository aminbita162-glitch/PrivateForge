"""Text analysis for the lexical index (C9): Persian and Latin text, prose and code.

NFKC, one form of ya and kaf, no diacritics, stopwords removed, split on spaces, ZWNJ and
punctuation. The steps are the same for stored text and for questions, so both meet in the
index. Nothing here keeps text.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Final

#: Longer runs are encoded data, not words.
MAX_TOKEN: Final = 40
_VARIANTS: Final = str.maketrans(
    {
        "\u064a": "\u06cc",
        "\u0649": "\u06cc",
        "\u0643": "\u06a9",
        "\u0629": "\u0647",
        "\u06c0": "\u0647",
        "\u0640": None,
    }
)
#: Marks that belong to a letter of the alphabet (alef with madda, ya with hamza).
_LETTER_MARKS: Final = frozenset("\u0653\u0654")
_WORD: Final = re.compile(r"[^\W_]+")
_CAMEL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

#: Words without a topic. The Persian file also has the pieces that the split at ZWNJ leaves,
#: such as the plural ending.
_PERSIAN: Final = Path(__file__).with_name("stopwords_fa.txt")
_ENGLISH: Final = """
a an and are as at be been but by can could did do does for from had has have he her his how i if
in into is it its me my no not of on or our she should so than that the their them then there these
they this those to too us was we were what when where which who whom why will with would you your
"""


def fold(text: str) -> str:
    """One spelling for every way to type the same word; case is kept."""
    marked = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in marked if c in _LETTER_MARKS or not unicodedata.combining(c))
    composed = unicodedata.normalize("NFC", plain).translate(_VARIANTS)
    # What did not join its letter is the hamza of a genitive, which many people leave out.
    return "".join(char for char in composed if not unicodedata.combining(char))


STOPWORDS: Final = frozenset(fold(_PERSIAN.read_text(encoding="utf-8")).split()) | frozenset(
    _ENGLISH.split()
)


def _digits(word: str) -> str:
    return "".join(
        str(unicodedata.decimal(char)) if unicodedata.decimal(char, None) is not None else char
        for char in word
    )


def tokens(text: str) -> list[str]:
    """The index terms of a text, in order. A name in camel case also counts by its parts."""
    found: list[str] = []
    for word in _WORD.findall(fold(text)):
        if len(word) > MAX_TOKEN:
            continue
        whole = _digits(word.casefold())
        if whole in STOPWORDS:
            continue
        found.append(whole)
        parts = _CAMEL.split(word) if word.isascii() else [word]
        if len(parts) > 1:
            found += [part for piece in parts if (part := piece.casefold()) not in STOPWORDS]
    return found
