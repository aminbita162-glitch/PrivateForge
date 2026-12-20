"""Primary keys: UUIDv7 generated in the application (B7)."""

from __future__ import annotations

import uuid

import uuid_utils


def new_id() -> uuid.UUID:
    """Return a new UUIDv7 (time-ordered, 48-bit unix-ms prefix)."""
    return uuid.UUID(str(uuid_utils.uuid7()))
