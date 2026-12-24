"""What is read aloud of a message: plain sentences, each with its language (Phase 14 D2)."""

from __future__ import annotations

import re
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final, Literal

Language = Literal["en", "fa"]

#: Piper reads a segment as a whole; short ones start sooner.
MAX_SEGMENT_CHARS: Final = 300
_FENCES: Final = ("```", "~~~")
#: No pattern can match its own opening character inside, so all of them run in linear time.
_RULE: Final = re.compile(r"^[\s|:*_=-]+$")
_PREFIX: Final = re.compile(r"^\s*(?:(?:#{1,6}|>|[-*+])\s+)+")
_LINK: Final = re.compile(r"!?\[([^\[\]]*)\]\([^()]*\)")
_DROPPED: Final = re.compile(
    r"\[SECRET:[^\[\]]*\]|\[\d{1,2}\]|<?https?://[^\s<>]+>?|</?[A-Za-z][^<>]*>|[*`~\\]+"
)
_SPACES: Final = re.compile(r"[\s_|]+")
_SENTENCE_END: Final = re.compile(r"(?<=[.!?:;\u061b\u061f\u2026])\s+")
_PERSIAN: Final = re.compile(r"[\u0600-\u06ff]")
_LATIN: Final = re.compile(r"[A-Za-z]")


@dataclass(frozen=True)
class Segment:
    text: str = field(repr=False)
    language: Language


def _lines(markdown: str) -> Iterator[str]:
    """The lines without code blocks and without lines that only draw something."""
    fence = ""
    for line in markdown.splitlines():
        start = line.strip()[:3]
        if fence:
            if start == fence:
                fence = ""
        elif start in _FENCES:
            fence = start
        elif not _RULE.match(line):
            yield line


def _plain(line: str) -> str:
    line = _LINK.sub(r"\1", _PREFIX.sub("", line))
    return _SPACES.sub(" ", _DROPPED.sub("", line)).strip()


def language_of(text: str, default: Language) -> Language:
    """Persian as soon as a third of the letters is; names of tools do not change the voice."""
    persian, latin = len(_PERSIAN.findall(text)), len(_LATIN.findall(text))
    if persian + latin == 0:
        return default
    return "fa" if 2 * persian >= latin else "en"


def segments(markdown: str) -> list[Segment]:
    found: list[Segment] = []
    language: Language = "en"
    for line in _lines(markdown):
        for sentence in _SENTENCE_END.split(_plain(line)):
            for part in textwrap.wrap(sentence, MAX_SEGMENT_CHARS, break_on_hyphens=False):
                if any(char.isalnum() for char in part):
                    language = language_of(part, language)
                    found.append(Segment(part, language))
    return found
