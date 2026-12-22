"""Recovery codes (C4): 10 codes of 128 random bits, shown once, stored as Argon2id hashes."""

from __future__ import annotations

import base64
import secrets
from typing import Final

CODE_COUNT: Final = 10
CODE_BYTES: Final = 16
_GROUP: Final = 5


def new_codes() -> list[str]:
    """Codes in groups of five base32 characters."""
    codes: list[str] = []
    for _ in range(CODE_COUNT):
        raw = base64.b32encode(secrets.token_bytes(CODE_BYTES)).decode("ascii").rstrip("=")
        codes.append("-".join(raw[i : i + _GROUP] for i in range(0, len(raw), _GROUP)))
    return codes


def canonical(code: str) -> str:
    """The hashed form: no separators or spaces, upper case."""
    return "".join(code.split()).replace("-", "").upper()
