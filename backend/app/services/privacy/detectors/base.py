"""Shared detector types and the filter for values of assignments and cues."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Protocol

from app.services.privacy.normalize import NormalizedText

MATCH_TIMEOUT_SECONDS: Final = 0.5


class SpanClass(StrEnum):
    """S is masked irreversibly, P is replaced by a reversible placeholder."""

    S = "S"
    P = "P"


@dataclass(frozen=True, slots=True)
class Detection:
    """A finding in normalized offsets; the value never appears in its repr."""

    start: int
    end: int
    kind: str
    span_class: SpanClass
    detector: str
    value: str = field(repr=False)


class Detector(Protocol):
    """One detection layer."""

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return every finding in the normalized text."""
        ...


# "!" and "?" are common in passwords, so they stay part of the value.
_TRAILING: Final = ".,;:)]}>\u060c\u061b\u061f"
_NOT_A_VALUE: Final = frozenset(
    {
        "any", "bool", "boolean", "bytes", "char", "false", "hidden", "int", "invalid",
        "missing", "nil", "none", "null", "number", "object", "optional", "required", "secret",
        "secretstr", "str", "string", "text", "true", "undefined", "unknown", "varchar",
        "password", "token",
    }
)  # fmt: skip
_REFERENCE: Final = re.compile(
    r"\$\{|\$\(|\$[A-Za-z_]|\{\{|%\(|%[A-Z_]+%|<[^<>]*>?$|(?:\*+|[xX]{3,}|\.{3,})$"
)
_CODE: Final = re.compile(
    r"(?:await |new )?[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*[(\[][^)\]]*$"
)
_ATTRIBUTE: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
_IDENTIFIER: Final = re.compile(r"[a-z]+(?:_[a-z]+)+$|[a-z]+(?:[A-Z][a-z]+)+$")
_WORDS: Final = re.compile(r"[^\W\d_]+(?:[ '-][^\W\d_]+)+[.!?:]?$")
_MIN_WITH_DIGIT: Final = 4
_MIN_WITHOUT_DIGIT: Final = 6


def trim_value(value: str) -> str:
    """Drop sentence and code punctuation after an unquoted value."""
    return value.rstrip(_TRAILING)


def is_secret_value(value: str, *, quoted: bool) -> bool:
    """Tell a literal secret from code, type names, references and labels."""
    if value.casefold() in _NOT_A_VALUE or _REFERENCE.match(value):
        return False
    if quoted:
        if _WORDS.match(value):
            return False
    elif _CODE.match(value) or _ATTRIBUTE.match(value) or _IDENTIFIER.match(value):
        return False
    has_digit = any(char.isdigit() for char in value)
    return len(value) >= (_MIN_WITH_DIGIT if has_digit else _MIN_WITHOUT_DIGIT)
