"""AES-256-GCM envelope tests (C3, D4): round-trip, tamper, AAD, wrap, KEK check."""

from __future__ import annotations

import os
import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.crypto.aead import (
    HEADER_BYTES,
    KEY_BYTES,
    MIN_CIPHERTEXT_BYTES,
    CryptoError,
    DecryptionError,
    Location,
    build_aad,
    check_dek_id,
    check_identifier,
    check_kek_id,
    decrypt,
    encrypt,
    make_kek_check,
    new_nonce,
    pack_header,
    parse_header,
    unwrap_key,
    verify_kek_check,
    wrap_key,
)

ROW = uuid.uuid4()
LOC = Location(table="messages", column="content_enc", row_id=ROW)
OTHER_ROW = Location(table="messages", column="content_enc", row_id=uuid.uuid4())
OTHER_COLUMN = Location(table="messages", column="error_free", row_id=ROW)


def _key() -> bytes:
    return os.urandom(KEY_BYTES)


def _sealed(key: bytes, plaintext: bytes, location: Location = LOC) -> bytes:
    return encrypt(key, kek_id=1, dek_id=7, location=location, plaintext=plaintext)


def test_round_trip() -> None:
    key = _key()
    blob = _sealed(key, b"hello canary-free world")
    assert decrypt(key, location=LOC, blob=blob) == b"hello canary-free world"


def test_ciphertext_layout_matches_c3() -> None:
    key = _key()
    plaintext = b"0123456789"
    blob = _sealed(key, plaintext)
    header = parse_header(blob)
    assert header.version == 1
    assert header.kek_id == 1
    assert header.dek_id == 7
    # [ver:1B][kek_id:2B][dek_id:4B][nonce:12B][ciphertext][tag:16B]
    assert len(blob) == HEADER_BYTES + 12 + len(plaintext) + 16


def test_tampered_ciphertext_fails() -> None:
    key = _key()
    blob = bytearray(_sealed(key, b"attack at dawn"))
    blob[HEADER_BYTES + 12] ^= 0x01
    with pytest.raises(DecryptionError):
        decrypt(key, location=LOC, blob=bytes(blob))


def test_tampered_tag_fails() -> None:
    key = _key()
    blob = bytearray(_sealed(key, b"attack at dawn"))
    blob[-1] ^= 0x80
    with pytest.raises(DecryptionError):
        decrypt(key, location=LOC, blob=bytes(blob))


def test_wrong_key_fails() -> None:
    blob = _sealed(_key(), b"secret material")
    with pytest.raises(DecryptionError):
        decrypt(_key(), location=LOC, blob=blob)


def test_aad_mismatch_swapped_row_fails() -> None:
    """Moving a ciphertext to another row must fail (AAD row_id)."""
    key = _key()
    blob = _sealed(key, b"row one")
    with pytest.raises(DecryptionError):
        decrypt(key, location=OTHER_ROW, blob=blob)


def test_aad_mismatch_swapped_column_fails() -> None:
    """Moving a ciphertext to another column must fail (AAD column)."""
    key = _key()
    blob = _sealed(key, b"column one")
    with pytest.raises(DecryptionError):
        decrypt(key, location=OTHER_COLUMN, blob=blob)


def test_short_and_malformed_blobs_fail() -> None:
    key = _key()
    for blob in (b"", b"\x01" * (MIN_CIPHERTEXT_BYTES - 1)):
        with pytest.raises(DecryptionError):
            decrypt(key, location=LOC, blob=blob)
    bad_version = bytearray(_sealed(key, b"x"))
    bad_version[0] = 2
    with pytest.raises(DecryptionError):
        decrypt(key, location=LOC, blob=bytes(bad_version))
    zero_dek = bytearray(_sealed(key, b"x"))
    zero_dek[3:7] = b"\x00\x00\x00\x00"
    with pytest.raises(DecryptionError):
        parse_header(bytes(zero_dek))


def test_identifier_and_id_validation() -> None:
    assert check_identifier("conversations") == "conversations"
    for name in ("Messages", "1messages", "messages-content", "", "m" * 64):
        with pytest.raises(CryptoError):
            check_identifier(name)
    assert check_kek_id(1) == 1
    assert check_kek_id(0xFFFF) == 0xFFFF
    for value in (0, 0x10000, -1):
        with pytest.raises(CryptoError):
            check_kek_id(value)
    assert check_dek_id(1) == 1
    for value in (0, 2**31, -5):
        with pytest.raises(CryptoError):
            check_dek_id(value)


def test_build_aad_depends_on_every_part() -> None:
    base = build_aad(LOC, 7)
    assert build_aad(LOC, 7) == base
    assert build_aad(Location("messages", "other_enc", ROW), 7) != base
    assert build_aad(Location("other", "content_enc", ROW), 7) != base
    assert build_aad(Location("messages", "content_enc", uuid.uuid4()), 7) != base
    assert build_aad(LOC, 8) != base


def test_pack_header_round_trip() -> None:
    blob = pack_header(0xFFFF, 0x7FFFFFFF) + b"\x00" * (MIN_CIPHERTEXT_BYTES - 7)
    header = parse_header(blob)
    assert (header.kek_id, header.dek_id) == (0xFFFF, 0x7FFFFFFF)


def test_wrap_and_unwrap_key() -> None:
    kek = _key()
    dek = _key()
    wrapped = wrap_key(kek, kek_id=1, dek_id=9, key=dek)
    assert unwrap_key(kek, kek_id=1, dek_id=9, wrapped=wrapped) == dek


def test_unwrap_rejects_wrong_kek_or_ids() -> None:
    kek = _key()
    wrapped = wrap_key(kek, kek_id=1, dek_id=9, key=_key())
    with pytest.raises(DecryptionError):
        unwrap_key(_key(), kek_id=1, dek_id=9, wrapped=wrapped)
    with pytest.raises(DecryptionError):
        unwrap_key(kek, kek_id=2, dek_id=9, wrapped=wrapped)
    with pytest.raises(DecryptionError):
        unwrap_key(kek, kek_id=1, dek_id=10, wrapped=wrapped)
    # A wrapped value that is not a 32-byte DEK is refused.
    bogus = encrypt(kek, kek_id=1, dek_id=9, location=LOC, plaintext=b"short")
    with pytest.raises(DecryptionError):
        unwrap_key(kek, kek_id=1, dek_id=9, wrapped=bogus)


def test_kek_check_blob() -> None:
    kek = _key()
    blob = make_kek_check(kek, kek_id=1)
    assert verify_kek_check(kek, kek_id=1, blob=blob) is True
    assert verify_kek_check(_key(), kek_id=1, blob=blob) is False
    assert verify_kek_check(kek, kek_id=2, blob=blob) is False
    assert verify_kek_check(kek, kek_id=1, blob=blob + b"x") is False


def test_key_length_is_enforced() -> None:
    with pytest.raises(CryptoError):
        encrypt(b"short", kek_id=1, dek_id=1, location=LOC, plaintext=b"x")


@given(
    plaintext=st.binary(max_size=64),
    count=st.integers(min_value=2, max_value=30),
)
def test_nonce_uniqueness_property(plaintext: bytes, count: int) -> None:
    """No nonce may repeat across encryptions (C3, GCM nonce budget)."""
    key = _key()
    nonces = {
        encrypt(key, kek_id=1, dek_id=1, location=LOC, plaintext=plaintext)[
            HEADER_BYTES : HEADER_BYTES + 12
        ]
        for _ in range(count)
    }
    assert len(nonces) == count
    assert all(len(nonce) == 12 for nonce in nonces)
    assert len(new_nonce()) == 12
