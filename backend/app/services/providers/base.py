"""Provider-neutral interface: payload, domain events and the error taxonomy (C12)."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Literal, Protocol

Role = Literal["system", "user", "assistant"]
ApiFlavor = Literal["responses", "chat_completions"]


class ErrorCode(StrEnum):
    """C12 taxonomy plus the codes of streams that end inside this process (C6)."""

    PROVIDER_RATE_LIMIT = "PROVIDER_RATE_LIMIT"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_5XX = "PROVIDER_5XX"
    PROVIDER_AUTH = "PROVIDER_AUTH"
    PROVIDER_CONTENT = "PROVIDER_CONTENT"
    NETWORK_BLOCKED = "NETWORK_BLOCKED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    CLIENT_SLOW = "CLIENT_SLOW"
    STREAM_INTERRUPTED = "STREAM_INTERRUPTED"
    PRIVACY_BLOCKED = "PRIVACY_BLOCKED"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"


#: Automatic retries before the first chunk (C6: at most 2; C12: a timeout only once).
MAX_RETRIES: Final[dict[ErrorCode, int]] = {
    ErrorCode.PROVIDER_RATE_LIMIT: 2,
    ErrorCode.PROVIDER_TIMEOUT: 1,
    ErrorCode.PROVIDER_5XX: 2,
}


def is_retriable(code: str) -> bool:
    return code in MAX_RETRIES


@dataclass(frozen=True)
class RawImage:
    """An original picture. It never leaves the system: only the local model may see it (C8)."""

    file_id: uuid.UUID
    content: bytes = field(repr=False)
    mime: str

    def digest(self) -> bytes:
        return hashlib.sha256(self.content).digest()


@dataclass(frozen=True)
class SanitizedImage:
    """A picture with black boxes: the only kind that an external provider accepts (C8)."""

    file_id: uuid.UUID
    content: bytes = field(repr=False)
    mime: str = "image/png"

    def digest(self) -> bytes:
        """Computed from the bytes on every call, never remembered (C8 step 8)."""
        return hashlib.sha256(self.content).digest()


@dataclass(frozen=True)
class Turn:
    """One message of the outgoing context."""

    role: Role
    content: str
    images: tuple[SanitizedImage | RawImage, ...] = ()


@dataclass(frozen=True)
class Payload:
    """Everything a provider receives. It is never logged (R-063)."""

    model_id: str
    api_flavor: ApiFlavor
    turns: tuple[Turn, ...]
    max_output_tokens: int
    #: Reasoning models get the long read timeout of C12.
    reasoning: bool = False

    def canonical(self) -> bytes:
        body = {
            "model_id": self.model_id,
            "api_flavor": self.api_flavor,
            "turns": [
                [turn.role, turn.content, *([_digests(turn)] if turn.images else [])]
                for turn in self.turns
            ],
            "max_output_tokens": self.max_output_tokens,
            "reasoning": self.reasoning,
        }
        text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return text.encode("utf-8")

    def sha256(self) -> bytes:
        return hashlib.sha256(self.canonical()).digest()


def _digests(turn: Turn) -> list[str]:
    return [image.digest().hex() for image in turn.images]


def sanitized_only(payload: Payload) -> bool:
    """Runtime guard of every external way out: no picture, or sanitized ones only."""
    return all(type(image) is SanitizedImage for turn in payload.turns for image in turn.images)


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    text: str


@dataclass(frozen=True)
class Usage:
    tokens_in: int
    tokens_out: int


@dataclass(frozen=True)
class Done:
    pass


@dataclass(frozen=True)
class StreamError:
    """Ends a stream; carries a code only, never a provider message."""

    code: ErrorCode

    @property
    def retriable(self) -> bool:
        return is_retriable(self.code)


DomainEvent = TextDelta | ReasoningDelta | Usage | Done | StreamError


class Provider(Protocol):
    """A stream ends with exactly one Done or StreamError.

    Closing the generator must close the upstream connection.
    """

    def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]: ...
