"""Request ids: UUIDv7, validated on input (header X-Request-ID)."""

from __future__ import annotations

import uuid
from typing import Final

import uuid_utils

HEADER: Final = "x-request-id"
_CANONICAL_LENGTH: Final = 36
_UUID_VERSION: Final = 7


def new_request_id() -> str:
    return str(uuid_utils.uuid7())


def parse_request_id(raw: str) -> str | None:
    """Return the canonical id if raw is a canonical UUIDv7 string, else None."""
    if len(raw) != _CANONICAL_LENGTH:
        return None
    try:
        parsed = uuid.UUID(raw)
    except ValueError:
        return None
    canonical = str(parsed)
    if canonical != raw.lower() or parsed.version != _UUID_VERSION:
        return None
    return canonical
