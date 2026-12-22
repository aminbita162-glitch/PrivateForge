"""KEK derivation, kek.meta and the in-memory KeyRing (C3, D1/D4)."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest

from app.core.crypto.aead import KEY_BYTES, CryptoError
from app.core.crypto.keys import (
    KEK_ARGON2,
    TEST_ARGON2,
    Argon2Params,
    KekMetaError,
    KeyRing,
    KeysLockedError,
    UnknownKeyError,
    check_params,
    derive_kek,
    kek_from_keyfile,
    new_meta_entry,
    new_salt,
    read_kek_meta,
    read_keyfile,
    write_kek_meta,
    zeroize,
)
from tests.core.crypto.conftest import UNIT_PARAMS


def test_derive_kek_is_deterministic_per_salt() -> None:
    salt = new_salt()
    first = derive_kek(b"pass phrase", salt=salt, params=UNIT_PARAMS)
    second = derive_kek(b"pass phrase", salt=salt, params=UNIT_PARAMS)
    assert bytes(first) == bytes(second)
    assert len(first) == KEY_BYTES
    other = derive_kek(b"pass phrase", salt=new_salt(), params=UNIT_PARAMS)
    assert bytes(other) != bytes(first)


def test_derive_kek_rejects_bad_input() -> None:
    with pytest.raises(CryptoError):
        derive_kek(b"", salt=new_salt(), params=UNIT_PARAMS)
    with pytest.raises(CryptoError):
        derive_kek(b"x" * 1025, salt=new_salt(), params=UNIT_PARAMS)
    with pytest.raises(CryptoError):
        derive_kek(b"pass", salt=b"short", params=UNIT_PARAMS)


def test_derive_kek_mixes_keyfile() -> None:
    """With a keyfile: HKDF(argon2 || keyfile, info "pf-kek-v1") (C3)."""
    salt = new_salt()
    without = derive_kek(b"pass", salt=salt, params=UNIT_PARAMS)
    with_file = derive_kek(b"pass", salt=salt, params=UNIT_PARAMS, keyfile=b"keyfile-bytes")
    assert bytes(without) != bytes(with_file)
    same = derive_kek(b"pass", salt=salt, params=UNIT_PARAMS, keyfile=b"keyfile-bytes")
    assert bytes(with_file) == bytes(same)
    with pytest.raises(CryptoError):
        derive_kek(b"pass", salt=salt, params=UNIT_PARAMS, keyfile=b"")


def test_kek_from_keyfile_needs_32_bytes() -> None:
    assert len(kek_from_keyfile(os.urandom(32))) == 32
    with pytest.raises(CryptoError):
        kek_from_keyfile(b"short")


def test_read_keyfile_missing_raises() -> None:
    with pytest.raises(CryptoError):
        read_keyfile(Path("/nonexistent/definitely-missing-file"))


def test_params_below_c3_minimum_are_refused() -> None:
    with pytest.raises(KekMetaError):
        check_params(TEST_ARGON2, allow_test_params=False)
    assert check_params(TEST_ARGON2, allow_test_params=True) == TEST_ARGON2
    assert check_params(KEK_ARGON2, allow_test_params=False) == KEK_ARGON2
    higher = Argon2Params(memory_kib=KEK_ARGON2.memory_kib, time_cost=4, parallelism=4)
    assert check_params(higher, allow_test_params=False) == higher


def test_kek_meta_round_trip(tmp_path: Path) -> None:
    meta = tmp_path / "kek.meta"
    entry = new_meta_entry(1, KEK_ARGON2, keyfile=True)
    write_kek_meta(meta, [entry])
    parsed = read_kek_meta(meta, allow_test_params=False)
    assert list(parsed) == [1]
    assert parsed[1].salt == entry.salt
    assert parsed[1].params == KEK_ARGON2
    assert parsed[1].keyfile is True


def test_kek_meta_keeps_entries_sorted_per_kek_id(tmp_path: Path) -> None:
    """A rotation commits the new entry before the old one is removed."""
    meta = tmp_path / "kek.meta"
    first = new_meta_entry(1, KEK_ARGON2, keyfile=False)
    second = new_meta_entry(2, KEK_ARGON2, keyfile=False)
    write_kek_meta(meta, [first, second])
    parsed = read_kek_meta(meta, allow_test_params=False)
    assert list(parsed) == [1, 2]
    write_kek_meta(meta, [second])
    assert list(read_kek_meta(meta, allow_test_params=False)) == [2]


def test_kek_meta_rejects_bad_content(tmp_path: Path) -> None:
    meta = tmp_path / "kek.meta"
    entry = new_meta_entry(1, KEK_ARGON2, keyfile=False)

    def write_raw(document: object) -> None:
        meta.write_text(json.dumps(document), encoding="utf-8")

    # missing file
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    # malformed json
    meta.write_text("{", encoding="utf-8")
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    # salt not base64
    write_raw(
        {
            "format": 1,
            "entries": [
                {
                    "kek_id": 1,
                    "salt": "!!!not-base64!!!",
                    "memory_kib": KEK_ARGON2.memory_kib,
                    "time_cost": KEK_ARGON2.time_cost,
                    "parallelism": KEK_ARGON2.parallelism,
                    "keyfile": False,
                }
            ],
        }
    )
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    # salt of wrong length
    write_raw(
        {
            "format": 1,
            "entries": [
                {
                    "kek_id": 1,
                    "salt": base64.b64encode(b"short").decode("ascii"),
                    "memory_kib": KEK_ARGON2.memory_kib,
                    "time_cost": KEK_ARGON2.time_cost,
                    "parallelism": KEK_ARGON2.parallelism,
                    "keyfile": False,
                }
            ],
        }
    )
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    # duplicate kek_id
    good = {
        "kek_id": 1,
        "salt": base64.b64encode(entry.salt).decode("ascii"),
        "memory_kib": KEK_ARGON2.memory_kib,
        "time_cost": KEK_ARGON2.time_cost,
        "parallelism": KEK_ARGON2.parallelism,
        "keyfile": False,
    }
    write_raw({"format": 1, "entries": [good, dict(good)]})
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    # unknown format / extra fields (strict pydantic)
    write_raw({"format": 2, "entries": [good]})
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    write_raw({"format": 1, "entries": [good], "extra": 1})
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    # parameters below C3 without the test allowance
    weak = dict(good, memory_kib=TEST_ARGON2.memory_kib, time_cost=TEST_ARGON2.time_cost)
    write_raw({"format": 1, "entries": [weak]})
    with pytest.raises(KekMetaError):
        read_kek_meta(meta, allow_test_params=False)
    assert read_kek_meta(meta, allow_test_params=True) != {}


def test_zeroize_overwrites_buffer() -> None:
    buffer = bytearray(b"sensitive-material")
    zeroize(buffer)
    assert bytes(buffer) == bytes(len(buffer))


def _unlocked(ring: KeyRing) -> bool:
    """Property reads are not narrowed across calls by the type checker."""
    return ring.unlocked


def test_key_ring_lifecycle() -> None:
    ring = KeyRing()
    with pytest.raises(KeysLockedError):
        ring.kek()
    with pytest.raises(KeysLockedError):
        _ = ring.kek_id
    kek = bytearray(os.urandom(32))
    ring.unlock(kek, 1)
    assert _unlocked(ring) is True
    assert ring.kek_id == 1
    assert ring.kek() == bytes(kek)
    dek = os.urandom(32)
    ring.add(9, dek)
    assert ring.has(9) is True
    assert ring.key(9) == dek
    with pytest.raises(UnknownKeyError):
        ring.key(10)

    ring.lock()
    assert _unlocked(ring) is False
    with pytest.raises(KeysLockedError):
        ring.key(9)


def test_key_ring_add_conflicts_and_forget() -> None:
    ring = KeyRing()
    ring.unlock(bytearray(os.urandom(32)), 1)
    dek = os.urandom(32)
    ring.add(5, dek)
    ring.add(5, dek)  # same material twice is accepted
    with pytest.raises(CryptoError):
        ring.add(5, os.urandom(32))
    with pytest.raises(CryptoError):
        ring.add(6, b"short")
    ring.forget(5)
    assert ring.has(5) is False
    with pytest.raises(UnknownKeyError):
        ring.key(5)
    ring.forget(5)  # forgetting twice is fine


def test_key_ring_unlock_replaces_previous_keys() -> None:
    ring = KeyRing()
    ring.unlock(bytearray(os.urandom(32)), 1)
    ring.add(9, os.urandom(32))
    ring.unlock(bytearray(os.urandom(32)), 2)
    assert ring.unlocked is True
    assert ring.kek_id == 2
    assert ring.has(9) is False  # previous DEKs were dropped
    with pytest.raises(CryptoError):
        ring.unlock(bytearray(b"short"), 3)
