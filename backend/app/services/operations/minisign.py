"""Verification of minisign signatures (ADR-017): the offline key of the owner.

Only the format is read here; the signature itself is checked by PyCA (R-065). Accepted is what
minisign writes by default: "ED", an Ed25519 signature over the BLAKE2b-512 hash of the file, and
a second signature that covers the trusted comment. The secret key never reaches this host.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from dataclasses import dataclass
from typing import Final

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

_KEY_ALGORITHM: Final = b"Ed"
_HASHED: Final = b"ED"
_ID_BYTES: Final = 8
_PUBLIC_BYTES: Final = 2 + _ID_BYTES + 32
_SIGNATURE_BYTES: Final = 2 + _ID_BYTES + 64
_GLOBAL_BYTES: Final = 64
_TRUSTED: Final = "trusted comment: "
_UNTRUSTED: Final = "untrusted comment:"
_SIGNATURE_LINES: Final = 4


class SignatureError(ValueError):
    """The key or the signature is not valid; carries no detail of the input."""


def _decode(text: str, size: int) -> bytes:
    try:
        raw = base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise SignatureError("not in the minisign format") from None
    if len(raw) != size:
        raise SignatureError("not in the minisign format")
    return raw


@dataclass(frozen=True)
class PublicKey:
    key_id: bytes
    key: bytes

    @classmethod
    def parse(cls, text: str) -> PublicKey:
        """The content of minisign.pub, or only its second line."""
        lines = [line for line in text.splitlines() if line.strip()]
        if lines and lines[0].startswith(_UNTRUSTED):
            lines = lines[1:]
        if len(lines) != 1:
            raise SignatureError("not in the minisign format")
        raw = _decode(lines[0], _PUBLIC_BYTES)
        if raw[:2] != _KEY_ALGORITHM:
            raise SignatureError("not in the minisign format")
        return cls(raw[2 : 2 + _ID_BYTES], raw[2 + _ID_BYTES :])

    @property
    def text(self) -> str:
        """One line, as it is stored."""
        return base64.b64encode(_KEY_ALGORITHM + self.key_id + self.key).decode("ascii")

    @property
    def label(self) -> str:
        """The id as minisign prints it."""
        return self.key_id[::-1].hex().upper()

    def verify(self, message: bytes, signature: str) -> None:
        """Raise SignatureError unless `signature` (a .minisig file) fits `message`."""
        lines = signature.strip().splitlines()
        if (
            len(lines) != _SIGNATURE_LINES
            or not lines[0].startswith(_UNTRUSTED)
            or not lines[2].startswith(_TRUSTED)
        ):
            raise SignatureError("not in the minisign format")
        raw = _decode(lines[1], _SIGNATURE_BYTES)
        value = raw[2 + _ID_BYTES :]
        if raw[:2] != _HASHED or raw[2 : 2 + _ID_BYTES] != self.key_id:
            raise SignatureError("signed with another key or in the legacy format")
        comment = lines[2].removeprefix(_TRUSTED).rstrip("\r").encode("utf-8")
        public = Ed25519PublicKey.from_public_bytes(self.key)
        try:
            public.verify(value, hashlib.blake2b(message).digest())
            public.verify(_decode(lines[3], _GLOBAL_BYTES), value + comment)
        except InvalidSignature:
            raise SignatureError("the signature does not fit") from None
