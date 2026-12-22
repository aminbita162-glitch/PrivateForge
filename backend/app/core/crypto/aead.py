"""AES-256-GCM with the self-describing ciphertext format of C3 (PyCA cryptography only).

Ciphertext: [ver:1B][kek_id:2B][dek_id:4B][nonce:12B][ciphertext][tag:16B]
AAD:        ver || table || column || row_id (16B uuid) || dek_id (4B)

Integers are big-endian. Nonces are 96-bit values from the OS CSPRNG. Table and
column names are restricted to lowercase identifiers; the encrypted columns of
the schema are checked for an unambiguous AAD concatenation by a test.

Wrapped keys (C3: AAD "wrap" | kek_id | dek_id): [nonce:12B][ciphertext][tag:16B]
with AAD b"wrap" || kek_id (2B) || dek_id (4B). The KEK check blob (DEV-7) has the
same layout and AAD b"kek-check" || kek_id (2B) over a fixed constant.

Every failure raises DecryptionError without detail, so callers cannot learn
which part of a ciphertext was wrong.
"""

from __future__ import annotations

import os
import re
import struct
import uuid
from dataclasses import dataclass
from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.crypto.compare import secure_compare

#: Ciphertext format version (C3).
VERSION: Final = 1
#: AES-256 key length in bytes.
KEY_BYTES: Final = 32
NONCE_BYTES: Final = 12
TAG_BYTES: Final = 16
_HEADER: Final = struct.Struct(">BHI")
#: Bytes before the nonce: ver, kek_id, dek_id.
HEADER_BYTES: Final = _HEADER.size
#: Smallest valid ciphertext (empty plaintext).
MIN_CIPHERTEXT_BYTES: Final = HEADER_BYTES + NONCE_BYTES + TAG_BYTES
MAX_KEK_ID: Final = 0xFFFF
#: dek_id is a PostgreSQL int (identity / key_registry.dek_id): positive int4.
MAX_DEK_ID: Final = 0x7FFFFFFF
_IDENTIFIER: Final = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_WRAP_LABEL: Final = b"wrap"
_CHECK_LABEL: Final = b"kek-check"
#: Plaintext of the KEK check blob (DEV-7); not secret, only proves the KEK.
KEK_CHECK_CONSTANT: Final = b"PrivateForge KEK check v1"


class CryptoError(Exception):
    """Base class of crypto failures (messages never contain key or data material)."""


class DecryptionError(CryptoError):
    """Authentication failed, the format is invalid, or the key does not match."""


@dataclass(frozen=True)
class Location:
    """Where a ciphertext belongs: the table/column/row part of the AAD."""

    table: str
    column: str
    row_id: uuid.UUID

    def __post_init__(self) -> None:
        check_identifier(self.table)
        check_identifier(self.column)


@dataclass(frozen=True)
class Header:
    """The parsed, still unauthenticated header of a ciphertext."""

    version: int
    kek_id: int
    dek_id: int


def _check_key(key: bytes) -> None:
    if len(key) != KEY_BYTES:
        msg = "key must be 32 bytes"
        raise CryptoError(msg)


def check_kek_id(kek_id: int) -> int:
    """Validate a kek_id for the 2-byte header field."""
    if not 1 <= kek_id <= MAX_KEK_ID:
        msg = "kek_id out of range"
        raise CryptoError(msg)
    return kek_id


def check_dek_id(dek_id: int) -> int:
    """Validate a dek_id for the 4-byte header field (positive int4)."""
    if not 1 <= dek_id <= MAX_DEK_ID:
        msg = "dek_id out of range"
        raise CryptoError(msg)
    return dek_id


def check_identifier(name: str) -> str:
    """Table and column names in the AAD are lowercase identifiers only."""
    if not _IDENTIFIER.match(name):
        msg = "table/column must be a lowercase identifier"
        raise CryptoError(msg)
    return name


def build_aad(location: Location, dek_id: int) -> bytes:
    """AAD of C3: ver || table || column || row_id(16B) || dek_id(4B)."""
    return b"".join(
        (
            bytes((VERSION,)),
            location.table.encode("ascii"),
            location.column.encode("ascii"),
            location.row_id.bytes,
            check_dek_id(dek_id).to_bytes(4, "big"),
        )
    )


def parse_header(blob: bytes) -> Header:
    """Parse the header; raises DecryptionError for a short blob or unknown version."""
    if len(blob) < MIN_CIPHERTEXT_BYTES:
        raise DecryptionError
    version, kek_id, dek_id = _HEADER.unpack_from(blob)
    if version != VERSION or not 1 <= dek_id <= MAX_DEK_ID or kek_id < 1:
        raise DecryptionError
    return Header(version=version, kek_id=kek_id, dek_id=dek_id)


def new_nonce() -> bytes:
    """A fresh 96-bit nonce from the OS CSPRNG (R-065)."""
    return os.urandom(NONCE_BYTES)


def seal_with_aad(key: bytes, aad: bytes, plaintext: bytes) -> bytes:
    """nonce || ciphertext || tag under a fresh nonce."""
    _check_key(key)
    nonce = new_nonce()
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def open_with_aad(key: bytes, aad: bytes, sealed: bytes) -> bytes:
    """Inverse of seal_with_aad; DecryptionError on any mismatch."""
    _check_key(key)
    if len(sealed) < NONCE_BYTES + TAG_BYTES:
        raise DecryptionError
    try:
        return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], aad)
    except InvalidTag:
        raise DecryptionError from None


def pack_header(kek_id: int, dek_id: int) -> bytes:
    """[ver:1B][kek_id:2B][dek_id:4B]."""
    return _HEADER.pack(VERSION, check_kek_id(kek_id), check_dek_id(dek_id))


def encrypt(key: bytes, *, kek_id: int, dek_id: int, location: Location, plaintext: bytes) -> bytes:
    """Encrypt one column value into the C3 ciphertext format."""
    header = pack_header(kek_id, dek_id)
    return header + seal_with_aad(key, build_aad(location, dek_id), plaintext)


def decrypt(key: bytes, *, location: Location, blob: bytes) -> bytes:
    """Decrypt a C3 ciphertext; the AAD is rebuilt from the expected location."""
    header = parse_header(blob)
    return open_with_aad(key, build_aad(location, header.dek_id), blob[HEADER_BYTES:])


def _wrap_aad(kek_id: int, dek_id: int) -> bytes:
    kek_part = check_kek_id(kek_id).to_bytes(2, "big")
    return _WRAP_LABEL + kek_part + check_dek_id(dek_id).to_bytes(4, "big")


def wrap_key(kek: bytes, *, kek_id: int, dek_id: int, key: bytes) -> bytes:
    """Wrap a 256-bit DEK under the KEK (AAD "wrap" | kek_id | dek_id)."""
    _check_key(key)
    return seal_with_aad(kek, _wrap_aad(kek_id, dek_id), key)


def unwrap_key(kek: bytes, *, kek_id: int, dek_id: int, wrapped: bytes) -> bytes:
    """Unwrap a DEK; DecryptionError if the KEK, ids or blob do not match."""
    key = open_with_aad(kek, _wrap_aad(kek_id, dek_id), wrapped)
    if len(key) != KEY_BYTES:
        raise DecryptionError
    return key


def _check_aad(kek_id: int) -> bytes:
    return _CHECK_LABEL + check_kek_id(kek_id).to_bytes(2, "big")


def make_kek_check(kek: bytes, *, kek_id: int) -> bytes:
    """KEK check blob (DEV-7): AEAD(KEK, constant) bound to kek_id."""
    return seal_with_aad(kek, _check_aad(kek_id), KEK_CHECK_CONSTANT)


def verify_kek_check(kek: bytes, *, kek_id: int, blob: bytes) -> bool:
    """True if `kek` is the KEK that produced the check blob for `kek_id`."""
    try:
        plaintext = open_with_aad(kek, _check_aad(kek_id), blob)
    except CryptoError:
        return False
    return secure_compare(plaintext, KEK_CHECK_CONSTANT)
