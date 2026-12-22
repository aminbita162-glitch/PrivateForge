"""KEK derivation, KEK metadata, and the in-memory KeyRing (C3).

KEK = Argon2id(passphrase, salt) with m=256 MiB, t=3, p=4 (C3; a benchmark may
raise these, never lower them). With a keyfile in attended mode:
KEK = HKDF-SHA256(argon2_output || keyfile_bytes, info "pf-kek-v1").
Unattended mode reads the KEK as the raw 32 bytes of the kek_keyfile secret.

The salt and the Argon2 parameters are not secret; they live in the plaintext
header file run/kek.meta (one entry per kek_id, so a KEK rotation can be
committed before the old entry is removed).

Reduced Argon2 parameters exist ONLY for tests and CI (red-risk note): they are
accepted only when the caller passes allow_test_params, which comes from the
setting PF_KDF_TEST_PARAMS that production refuses (app.core.config).

Zeroization is best effort (D1): key material is kept in bytearray objects that
lock() overwrites; transient bytes copies handed to the AES implementation
cannot be wiped from Python.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.crypto.aead import KEY_BYTES, CryptoError, check_kek_id
from app.core.crypto.compare import secure_compare

SALT_BYTES: Final = 16
HKDF_INFO: Final = b"pf-kek-v1"
#: Upper bound for a passphrase received from the CLI or the unlock socket.
MAX_PASSPHRASE_BYTES: Final = 1024


class KeysLockedError(CryptoError):
    """The key ring is locked (no KEK in memory)."""


class UnknownKeyError(CryptoError):
    """No key with this dek_id is loaded."""


class KekMetaError(CryptoError):
    """run/kek.meta is missing, malformed, or has unacceptable parameters."""


@dataclass(frozen=True)
class Argon2Params:
    """Argon2id cost parameters (memory in KiB)."""

    memory_kib: int
    time_cost: int
    parallelism: int

    def is_at_least(self, other: Argon2Params) -> bool:
        return (
            self.memory_kib >= other.memory_kib
            and self.time_cost >= other.time_cost
            and self.parallelism >= other.parallelism
        )


#: C3 KEK parameters: m=256 MiB, t=3, p=4.
KEK_ARGON2: Final = Argon2Params(memory_kib=256 * 1024, time_cost=3, parallelism=4)
#: Test-only parameters (refused unless PF_KDF_TEST_PARAMS, which production refuses).
TEST_ARGON2: Final = Argon2Params(memory_kib=64, time_cost=1, parallelism=1)


def check_params(params: Argon2Params, *, allow_test_params: bool) -> Argon2Params:
    """Refuse parameters below C3 unless test parameters are explicitly allowed."""
    if not allow_test_params and not params.is_at_least(KEK_ARGON2):
        msg = "argon2 parameters below the C3 minimum"
        raise KekMetaError(msg)
    return params


def zeroize(buffer: bytearray) -> None:
    """Overwrite a buffer in place (best effort)."""
    buffer[:] = bytes(len(buffer))


def new_salt() -> bytes:
    return os.urandom(SALT_BYTES)


def derive_kek(
    passphrase: bytes | bytearray,
    *,
    salt: bytes,
    params: Argon2Params,
    keyfile: bytes | None = None,
) -> bytearray:
    """Derive the 256-bit KEK from the passphrase (and optional keyfile), C3."""
    if not passphrase or len(passphrase) > MAX_PASSPHRASE_BYTES:
        msg = "passphrase length out of range"
        raise CryptoError(msg)
    if len(salt) != SALT_BYTES:
        msg = "salt must be 16 bytes"
        raise CryptoError(msg)
    raw = bytearray(
        hash_secret_raw(
            bytes(passphrase),
            salt,
            time_cost=params.time_cost,
            memory_cost=params.memory_kib,
            parallelism=params.parallelism,
            hash_len=KEY_BYTES,
            type=Type.ID,
        )
    )
    if keyfile is None:
        return raw
    if not keyfile:
        msg = "keyfile is empty"
        raise CryptoError(msg)
    material = bytearray(raw + keyfile)
    zeroize(raw)
    try:
        hkdf = HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=HKDF_INFO)
        return bytearray(hkdf.derive(bytes(material)))
    finally:
        zeroize(material)


def kek_from_keyfile(data: bytes) -> bytearray:
    """Unattended mode: the kek_keyfile secret holds the raw 32 KEK bytes (C3)."""
    if len(data) != KEY_BYTES:
        msg = "kek keyfile must hold exactly 32 bytes"
        raise CryptoError(msg)
    return bytearray(data)


def read_keyfile(path: Path) -> bytes:
    """Read a keyfile (raw bytes; never logged)."""
    try:
        return path.read_bytes()
    except OSError:
        msg = "keyfile unreadable"
        raise CryptoError(msg) from None


class _MetaEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    kek_id: int = Field(ge=1, le=0xFFFF)
    salt: str = Field(min_length=1, max_length=64)
    memory_kib: int = Field(ge=8)
    time_cost: int = Field(ge=1)
    parallelism: int = Field(ge=1)
    keyfile: bool


class _MetaFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    format: int = Field(ge=1, le=1)
    entries: list[_MetaEntry] = Field(min_length=1, max_length=8)


@dataclass(frozen=True)
class KekMetaEntry:
    """Salt and Argon2 parameters of one KEK generation."""

    kek_id: int
    salt: bytes
    params: Argon2Params
    keyfile: bool


def new_meta_entry(kek_id: int, params: Argon2Params, *, keyfile: bool) -> KekMetaEntry:
    return KekMetaEntry(
        kek_id=check_kek_id(kek_id), salt=new_salt(), params=params, keyfile=keyfile
    )


def read_kek_meta(path: Path, *, allow_test_params: bool) -> dict[int, KekMetaEntry]:
    """Parse run/kek.meta into {kek_id: entry}; KekMetaError on any problem."""
    try:
        parsed = _MetaFile.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        msg = "kek.meta missing or malformed"
        raise KekMetaError(msg) from None
    entries: dict[int, KekMetaEntry] = {}
    for item in parsed.entries:
        try:
            salt = base64.b64decode(item.salt, validate=True)
        except ValueError:
            msg = "kek.meta salt is not base64"
            raise KekMetaError(msg) from None
        if len(salt) != SALT_BYTES or item.kek_id in entries:
            msg = "kek.meta entry invalid"
            raise KekMetaError(msg)
        params = Argon2Params(item.memory_kib, item.time_cost, item.parallelism)
        entries[item.kek_id] = KekMetaEntry(
            kek_id=item.kek_id,
            salt=salt,
            params=check_params(params, allow_test_params=allow_test_params),
            keyfile=item.keyfile,
        )
    return entries


def write_kek_meta(path: Path, entries: list[KekMetaEntry]) -> None:
    """Atomically replace run/kek.meta (not secret: salt and parameters only)."""
    document = {
        "format": 1,
        "entries": [
            {
                "kek_id": entry.kek_id,
                "salt": base64.b64encode(entry.salt).decode("ascii"),
                "memory_kib": entry.params.memory_kib,
                "time_cost": entry.params.time_cost,
                "parallelism": entry.params.parallelism,
                "keyfile": entry.keyfile,
            }
            for entry in sorted(entries, key=lambda e: e.kek_id)
        ],
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


class KeyRing:
    """In-memory KEK and DEKs with explicit unlock()/lock() (single process, DEV-5)."""

    def __init__(self) -> None:
        self._kek: bytearray | None = None
        self._kek_id: int | None = None
        self._keys: dict[int, bytearray] = {}

    @property
    def unlocked(self) -> bool:
        return self._kek is not None

    def unlock(self, kek: bytearray, kek_id: int) -> None:
        """Hold the KEK (the ring takes ownership of the buffer)."""
        if len(kek) != KEY_BYTES:
            msg = "kek must be 32 bytes"
            raise CryptoError(msg)
        self.lock()
        self._kek = kek
        self._kek_id = check_kek_id(kek_id)

    def lock(self) -> None:
        """Forget every key; buffers are overwritten first (best effort)."""
        if self._kek is not None:
            zeroize(self._kek)
        for buffer in self._keys.values():
            zeroize(buffer)
        self._kek = None
        self._kek_id = None
        self._keys.clear()

    def _require_unlocked(self) -> bytearray:
        if self._kek is None:
            raise KeysLockedError
        return self._kek

    @property
    def kek_id(self) -> int:
        self._require_unlocked()
        if self._kek_id is None:
            raise KeysLockedError
        return self._kek_id

    def kek(self) -> bytes:
        return bytes(self._require_unlocked())

    def add(self, dek_id: int, key: bytes) -> None:
        """Hold a DEK; replacing an existing dek_id with other material is refused."""
        self._require_unlocked()
        if len(key) != KEY_BYTES:
            msg = "dek must be 32 bytes"
            raise CryptoError(msg)
        existing = self._keys.get(dek_id)
        if existing is not None:
            if not secure_compare(existing, key):
                msg = "dek_id already loaded with different key material"
                raise CryptoError(msg)
            return
        self._keys[dek_id] = bytearray(key)

    def has(self, dek_id: int) -> bool:
        return self.unlocked and dek_id in self._keys

    def key(self, dek_id: int) -> bytes:
        self._require_unlocked()
        buffer = self._keys.get(dek_id)
        if buffer is None:
            raise UnknownKeyError
        return bytes(buffer)

    def forget(self, dek_id: int) -> None:
        buffer = self._keys.pop(dek_id, None)
        if buffer is not None:
            zeroize(buffer)
