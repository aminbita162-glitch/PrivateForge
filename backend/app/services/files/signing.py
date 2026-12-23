"""Signed download URLs (C8): HMAC, 60 seconds, single use.

The HMAC key is derived from the active global DEK with an info string, so
every unlock changes the keys without any stored state, and the token never
depends on a stored secret (R-065: HMAC through the cryptography package).

The URL path is signed, not the file name: the token binds the file id, the
expiry and a nonce; the nonce is remembered as spent, so a replayed URL is
refused even inside its validity window. DEV-5 (one process) makes the
in-memory spent-nonce set the single owner of that state.
"""

from __future__ import annotations

import base64
import secrets
import uuid
from typing import Final

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.hmac import HMAC
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.clock import Clock
from app.core.crypto.compare import secure_compare
from app.core.crypto.registry import KeyService

#: Validity of a signed URL (C8: 60 s).
URL_VALIDITY_S: Final = 60
#: HKDF info of the URL-signing key (own domain, never mixed with others).
_INFO: Final = b"pf-url-sign-v1"
_NONCE_BYTES: Final = 16


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


class UrlSigner:
    """Sign and verify download URLs; spent nonces are kept in memory."""

    def __init__(self, keys: KeyService, clock: Clock) -> None:
        self._keys = keys
        self._clock = clock
        self._spent: dict[str, float] = {}

    def _key(self) -> bytes:
        dek = self._keys.ring.key(self._keys.active_global())
        hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO)
        return hkdf.derive(dek)

    def _tag(self, file_id: uuid.UUID, exp: int, nonce: bytes) -> bytes:
        signer = HMAC(self._key(), hashes.SHA256())
        signer.update(file_id.bytes + str(exp).encode("ascii") + nonce)
        return signer.finalize()

    def sign(self, file_id: uuid.UUID) -> str:
        """A fresh single-use URL path for the file, valid for 60 seconds."""
        now = self._clock.now()
        exp = int(now.timestamp()) + URL_VALIDITY_S
        nonce = secrets.token_bytes(_NONCE_BYTES)
        token = _b64(nonce) + "." + _b64(self._tag(file_id, exp, nonce))
        return f"/api/v1/files/{file_id}/download?exp={exp}&token={token}"

    def verify(self, file_id: uuid.UUID, exp: int, token: str) -> bool:
        """Constant-time tag check plus expiry plus single-use nonce."""
        now = self._clock.now()
        self._prune(now.timestamp())
        if exp < now.timestamp() or exp > now.timestamp() + URL_VALIDITY_S:
            return False
        try:
            nonce_text, _, tag_text = token.partition(".")
            nonce = _unb64(nonce_text)
            want = self._tag(file_id, exp, nonce)
        except (ValueError, TypeError):
            return False
        if not secure_compare(want, _unb64(tag_text)) or len(nonce) != _NONCE_BYTES:
            return False
        marker = f"{file_id}:{_b64(nonce)}"
        if marker in self._spent:
            return False
        self._spent[marker] = float(exp)
        return True

    def _prune(self, now: float) -> None:
        stale = [key for key, exp in self._spent.items() if exp < now]
        for key in stale:
            del self._spent[key]
