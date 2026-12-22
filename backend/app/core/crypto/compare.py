"""Constant-time comparison helpers (R-065): secrets, MACs and tokens never use ==."""

from __future__ import annotations

import hmac


def secure_compare(left: bytes | bytearray | str, right: bytes | bytearray | str) -> bool:
    """Constant-time equality; str values are compared as UTF-8.

    Mixed types (bytes vs str) are never equal, which avoids an implicit encoding
    choice at call sites.
    """
    if isinstance(left, str) and isinstance(right, str):
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    if isinstance(left, str) or isinstance(right, str):
        return False
    return hmac.compare_digest(bytes(left), bytes(right))
