"""Replace spans: secrets irreversibly, PII by placeholders of a pseudonym map."""

import hashlib
import hmac
from collections.abc import Iterable
from typing import Final, Protocol

from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.engine import Span

_TAG_LENGTH: Final = 4


class PseudonymMap(Protocol):
    """Stable placeholders per conversation; the stored version arrives in Phase 10."""

    def placeholder(self, kind: str, value: str) -> str:
        """Return ``<KIND_n>``; the same kind and value give the same placeholder."""
        ...


def secret_tag(value: str, pepper: bytes) -> str:
    """Return the first hex characters of the keyed hash of a normalized secret."""
    if not pepper:
        message = "the pepper must not be empty"
        raise ValueError(message)
    compact = "".join(value.split()).replace("-", "")
    return hmac.new(pepper, compact.encode("utf-8"), hashlib.sha256).hexdigest()[:_TAG_LENGTH]


def mask(text: str, spans: Iterable[Span], pepper: bytes, pseudonyms: PseudonymMap) -> str:
    """Return the text with every span replaced; spans must not overlap."""
    parts: list[str] = []
    position = 0
    for span in sorted(spans, key=lambda item: item.start):
        if span.start < position or span.end > len(text):
            message = "spans overlap or leave the text"
            raise ValueError(message)
        parts.append(text[position : span.start])
        if span.span_class == SpanClass.S:
            parts.append(f"[SECRET:{span.kind}:{secret_tag(span.value, pepper)}]")
        else:
            parts.append(pseudonyms.placeholder(span.kind, span.value))
        position = span.end
    parts.append(text[position:])
    return "".join(parts)
