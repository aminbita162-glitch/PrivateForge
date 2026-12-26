"""Vault tests (C8 D1/D3): stream round-trip, tamper, AAD binding, promotion."""

from __future__ import annotations

import errno
import hashlib
import io
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from app.core.crypto.aead import DecryptionError
from app.core.crypto.registry import KeyService
from app.services.files.vault import (
    Vault,
    VaultError,
    VaultFullError,
    VaultUnavailableError,
    new_object_key,
)
from tests.core.crypto.fakes import MemoryKeyStore


async def unlocked_keys() -> KeyService:
    keys = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    return keys


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = await unlocked_keys()
    yield service
    service.lock()


def png_bytes(width: int = 20, height: int = 10) -> bytes:
    image = Image.new("RGB", (width, height), color=(30, 60, 90))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


async def test_round_trip_and_hash(tmp_path: Path, keys: KeyService) -> None:
    vault = Vault(tmp_path, keys)
    dek_id = keys.active_global()
    file_id = uuid.uuid4()
    plaintext = png_bytes()
    key, sha256, size = vault.write(file_id, dek_id, [plaintext])
    assert key.startswith("q/")
    assert sha256 == hashlib.sha256(plaintext).digest()
    assert size == len(plaintext)
    assert vault.exists(key)
    assert vault.read_bytes(file_id, key) == plaintext


async def test_tampered_frame_fails_closed(tmp_path: Path, keys: KeyService) -> None:
    vault = Vault(tmp_path, keys)
    dek_id = keys.active_global()
    file_id = uuid.uuid4()
    plaintext = b"x" * (70_000)
    key, _, _ = vault.write(file_id, dek_id, [plaintext])
    target = tmp_path / "q" / key.removeprefix("q/")
    raw = bytearray(target.read_bytes())
    raw[-1] ^= 0x01
    target.write_bytes(bytes(raw))
    with pytest.raises(DecryptionError):
        vault.read_bytes(file_id, key)


async def test_bytes_are_bound_to_the_file_row(tmp_path: Path, keys: KeyService) -> None:
    """AAD carries the file id: ciphertext moved to another file does not open."""
    vault = Vault(tmp_path, keys)
    dek_id = keys.active_global()
    file_id = uuid.uuid4()
    key, _sha, _size = vault.write(file_id, dek_id, [b"content"])
    with pytest.raises(DecryptionError):
        vault.read_bytes(uuid.uuid4(), key)


async def test_promotion_keeps_the_original_until_the_row_has_moved(
    tmp_path: Path, keys: KeyService
) -> None:
    vault = Vault(tmp_path, keys)
    dek_id = keys.active_global()
    file_id = uuid.uuid4()
    plaintext = png_bytes()
    old_key, _sha, _size = vault.write(file_id, dek_id, [plaintext])
    new_key = vault.promote(old_key)
    assert new_key is not None
    assert new_key.startswith("c/")
    assert vault.read_bytes(file_id, old_key) == plaintext
    assert vault.read_bytes(file_id, new_key) == plaintext
    assert vault.promote(old_key) == new_key, "a repeated promotion gives the same object"
    assert vault.remove(old_key)
    assert vault.promote(old_key) is None
    with pytest.raises(VaultError):
        vault.read_bytes(file_id, old_key)


async def test_promote_recovers_from_a_crashed_earlier_attempt(
    tmp_path: Path, keys: KeyService
) -> None:
    """A leftover partial c/ copy from a crash must not block promotion (C8 D3)."""
    vault = Vault(tmp_path, keys)
    dek_id = keys.active_global()
    file_id = uuid.UUID(int=0xC0FFEE)
    plaintext = png_bytes()
    old_key, _, _ = vault.write(file_id, dek_id, [plaintext])
    name = old_key.removeprefix("q/")
    clean = tmp_path / "c"
    # A crash left a half-written clean copy behind (write() made c/).
    (clean / (name + ".part")).write_bytes(plaintext[:5])
    new_key = vault.promote(old_key)
    assert new_key is not None
    assert vault.read_bytes(file_id, new_key) == plaintext
    assert not (clean / (name + ".part")).exists()


LATER = datetime(9999, 1, 1, tzinfo=UTC)
EARLIER = datetime(2000, 1, 1, tzinfo=UTC)


async def test_remove_and_orphans(tmp_path: Path, keys: KeyService) -> None:
    vault = Vault(tmp_path, keys)
    dek_id = keys.active_global()
    file_id = uuid.uuid4()
    first, _, _ = vault.write(file_id, dek_id, [b"one"])
    second, _, _ = vault.write(file_id, dek_id, [b"two"])
    assert vault.orphan_copies({first}, LATER) == [second]
    assert vault.orphan_copies({first}, EARLIER) == [], "an upload in flight has no row yet"
    assert vault.remove(second)
    assert not vault.exists(second)
    assert vault.orphan_copies({first}, LATER) == []


def test_object_names_are_random() -> None:
    names = {new_object_key() for _ in range(64)}
    assert len(names) == 64
    for name in names:
        assert name.startswith("q/")
        assert len(name) == len("q/") + 32


async def test_missing_object_is_an_error(tmp_path: Path, keys: KeyService) -> None:
    vault = Vault(tmp_path, keys)
    with pytest.raises(VaultError):
        vault.read_bytes(uuid.uuid4(), "q/" + "0" * 32)


@pytest.mark.parametrize(
    ("code", "expected"), [(errno.ENOSPC, VaultFullError), (errno.EIO, VaultUnavailableError)]
)
async def test_a_failing_volume_is_told_apart_and_leaves_nothing(
    tmp_path: Path, keys: KeyService, monkeypatch: pytest.MonkeyPatch, code: int, expected: type
) -> None:
    vault = Vault(tmp_path, keys)
    kept, _, _ = vault.write(uuid.uuid4(), keys.active_global(), [b"kept"])

    def broken(_: int) -> None:
        raise OSError(code, "synthetic")

    monkeypatch.setattr("app.services.files.vault.os.fsync", broken)
    with pytest.raises(expected):
        vault.write(uuid.uuid4(), keys.active_global(), [b"lost"])
    with pytest.raises(expected):
        vault.promote(kept)
    assert [path.name for path in sorted(tmp_path.rglob("*")) if path.is_file()] == [kept[2:]]
