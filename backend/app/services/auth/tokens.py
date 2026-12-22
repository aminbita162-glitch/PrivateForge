"""Random tokens, their stored hashes, CSRF tokens and keyed fingerprints (C4)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from typing import Final

#: 256-bit random session and pre-auth tokens.
TOKEN_BYTES: Final = 32
#: Seed of the per-session CSRF token.
CSRF_SEED_BYTES: Final = 32
#: Shortest accepted install pepper.
MIN_PEPPER_BYTES: Final = 16


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def new_csrf_seed() -> bytes:
    return secrets.token_bytes(CSRF_SEED_BYTES)


def token_hash(token: str) -> bytes:
    """SHA-256 of a token; only this value is stored (the token has 256 bits of entropy)."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def csrf_token(seed: bytes, session_id: uuid.UUID) -> str:
    """HMAC-SHA256(csrf_seed, session_id), hex."""
    return hmac.new(seed, session_id.bytes, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class ClientInfo:
    """Keyed hashes of the client address and user agent (never the raw values)."""

    ip_hash: bytes
    ua_hash: bytes


class Fingerprinter:
    """HMAC-SHA256 under the install pepper, with one label per purpose."""

    def __init__(self, pepper: bytes) -> None:
        if len(pepper) < MIN_PEPPER_BYTES:
            msg = "the pepper is too short"
            raise ValueError(msg)
        self._pepper = pepper

    def _mac(self, label: str, value: str) -> bytes:
        message = f"{label}:{value}".encode("utf-8", "surrogatepass")
        return hmac.new(self._pepper, message, hashlib.sha256).digest()

    def client(self, ip: str, user_agent: str) -> ClientInfo:
        return ClientInfo(ip_hash=self._mac("ip", ip), ua_hash=self._mac("ua", user_agent))

    def account_key(self, email: str) -> str:
        """auth_throttle key of an account; the same for known and unknown addresses."""
        return "acct:" + self._mac("acct", email.casefold()).hex()


def ip_key(client: ClientInfo) -> str:
    """auth_throttle key of a client address."""
    return "ip:" + client.ip_hash.hex()
