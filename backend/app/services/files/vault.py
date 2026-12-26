"""Quarantine vault (C8): encrypted object bytes under q/ and c/.

Objects are written only through the chunked AES-GCM stream of C3
(core.crypto.stream): 64 KiB frames, each bound to the file row by its AAD, so
bytes cannot be swapped between files, truncated or extended. The plaintext
SHA-256 is computed while the frames are sealed. Promotion q/ -> c/ has a fixed
order: copy and verify, move the row, remove the q/ copy. After a crash the row
therefore always names an intact object; the reconciliation job removes the other.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import uuid
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Final

from app.core.crypto import aead, stream
from app.core.crypto.registry import KeyService
from app.core.errors import is_storage_full
from app.services.files.store import CLEAN_PREFIX, QUARANTINE_PREFIX

#: Random part of an object name (C8: random names; never the owner's).
OBJECT_NAME_BYTES: Final = 16
#: The AAD location of object bytes: bound to the file row.
BYTES_TABLE: Final = "files"
BYTES_COLUMN: Final = "bytes"


class VaultError(Exception):
    """Every vault failure is fail-closed and carries no content."""


class VaultUnavailableError(VaultError):
    """The volume failed, not the object: the same call may work later."""


class VaultFullError(VaultUnavailableError):
    """No space left on the volume."""


def _volume_error(message: str, exc: OSError) -> VaultUnavailableError:
    return VaultFullError(message) if is_storage_full(exc) else VaultUnavailableError(message)


def new_object_key(prefix: str = QUARANTINE_PREFIX) -> str:
    """A random object name under `prefix` (C8: stored under random names)."""
    return prefix + secrets.token_hex(OBJECT_NAME_BYTES)


def _path(root: Path, object_key: str) -> Path:
    prefix, _, name = object_key.partition("/")
    if prefix not in (QUARANTINE_PREFIX.rstrip("/"), CLEAN_PREFIX.rstrip("/")) or not name:
        raise VaultError("invalid object key")
    return root / prefix / name


class Vault:
    """The q/ and c/ halves of one files volume."""

    def __init__(self, root: Path, keys: KeyService) -> None:
        self._root = Path(root)
        self._keys = keys

    def _dek(self, dek_id: int) -> bytes:
        return self._keys.ring.key(dek_id)

    def _location(self, file_id: uuid.UUID) -> aead.Location:
        return aead.Location(table=BYTES_TABLE, column=BYTES_COLUMN, row_id=file_id)

    def prepare(self) -> None:
        """Create the directory halves; idempotent."""
        (self._root / QUARANTINE_PREFIX).mkdir(parents=True, exist_ok=True)
        (self._root / CLEAN_PREFIX).mkdir(parents=True, exist_ok=True)

    def write(
        self,
        file_id: uuid.UUID,
        dek_id: int,
        chunks: Iterable[bytes],
        *,
        prefix: str = QUARANTINE_PREFIX,
    ) -> tuple[str, bytes, int]:
        """Seal `chunks` into a fresh object; return key, sha256 and size.

        Everything from outside goes to q/; only the worker writes its own output to c/.

        Written to a temporary name and renamed, so no half-written object is
        ever visible under its final random name.
        """
        self.prepare()
        key = new_object_key(prefix)
        target = _path(self._root, key)
        tmp = target.with_name(target.name + ".part")
        digest = hashlib.sha256()
        size = 0
        key_bytes = self._dek(dek_id)
        location = self._location(file_id)

        def counted(chunks: Iterable[bytes]) -> Iterator[bytes]:
            nonlocal size
            for chunk in chunks:
                digest.update(chunk)
                size += len(chunk)
                yield chunk

        try:
            with tmp.open("wb") as handle:
                for piece in stream.encrypt_stream(
                    key_bytes,
                    kek_id=self._keys.ring.kek_id,
                    dek_id=dek_id,
                    location=location,
                    chunks=counted(chunks),
                ):
                    handle.write(piece)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, target)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise _volume_error("write failed", exc) from None
        return key, digest.digest(), size

    def read(self, file_id: uuid.UUID, object_key: str) -> Iterator[bytes]:
        """Yield the authenticated plaintext frames of one object.

        The stream header names the DEK (C3 self-describing format); the key
        must be loaded in this process (fail-closed otherwise).
        """
        path = _path(self._root, object_key)
        if not path.is_file():
            raise VaultError("object missing")
        try:
            with path.open("rb") as handle:
                header = handle.read(aead.HEADER_BYTES)
                dek_id = stream.stream_dek_id(header)
                handle.seek(0)
                key_bytes = self._dek(dek_id)
                yield from stream.decrypt_stream(
                    key_bytes, location=self._location(file_id), read=handle.read
                )
        except OSError as exc:
            raise _volume_error("read failed", exc) from None

    def read_bytes(self, file_id: uuid.UUID, object_key: str) -> bytes:
        """The whole decrypted object (caps keep this bounded)."""
        return b"".join(self.read(file_id, object_key))

    def promote(self, old_key: str) -> str | None:
        """Write a verified c/ copy of a q/ object; the new key, or None without a source.

        The q/ object stays: the caller moves the row first and then calls remove(), so
        the row never names bytes that are gone.
        """
        source = _path(self._root, old_key)
        if not old_key.startswith(QUARANTINE_PREFIX) or not source.is_file():
            return None
        new_key = CLEAN_PREFIX + old_key.removeprefix(QUARANTINE_PREFIX)
        target = _path(self._root, new_key)
        tmp = target.with_name(target.name + ".part")
        try:
            digest = hashlib.sha256()
            with source.open("rb") as src, tmp.open("wb") as dst:
                while piece := src.read(1024 * 1024):
                    digest.update(piece)
                    dst.write(piece)
                dst.flush()
                os.fsync(dst.fileno())
            with tmp.open("rb") as copy:
                if hashlib.file_digest(copy, "sha256").digest() != digest.digest():
                    tmp.unlink(missing_ok=True)
                    raise VaultError("copy mismatch")
            os.replace(tmp, target)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise _volume_error("promotion failed", exc) from None
        return new_key

    def remove(self, object_key: str) -> bool:
        """Delete one object's bytes wherever they are (purge job)."""
        path = _path(self._root, object_key)
        if path.is_file():
            path.unlink()
            return True
        return False

    def exists(self, object_key: str) -> bool:
        return _path(self._root, object_key).is_file()

    def orphan_copies(self, known: set[str], written_before: datetime) -> list[str]:
        """Objects of a certain age that no row names (reconcile).

        An upload writes its bytes before its row, so a young object is not an orphan yet.
        """
        found: list[str] = []
        newest = written_before.timestamp()
        for prefix in (QUARANTINE_PREFIX, CLEAN_PREFIX):
            half = self._root / prefix
            if not half.is_dir():
                continue
            for entry in sorted(half.iterdir()):
                key = prefix + entry.name
                if entry.is_file() and key not in known and entry.stat().st_mtime <= newest:
                    found.append(key)
        return found
