"""Sealed columns and the typed encryption helpers (D3, D4)."""

from __future__ import annotations

import os
import uuid

import pytest

from app.core.crypto import aead
from app.core.crypto.aead import KEY_BYTES, CryptoError, DecryptionError, Location
from app.core.crypto.columns import (
    ColumnRef,
    EncryptedBytes,
    EncryptedJSON,
    EncryptedText,
    JSONValue,
    Sealed,
    composite_row_id,
)
from app.core.crypto.registry import KeyService

ROW = uuid.uuid4()


def _ref(dek_id: int) -> ColumnRef:
    return ColumnRef(table="messages", column="content_enc", row_id=ROW, dek_id=dek_id)


def test_sealed_parses_and_hides_the_blob() -> None:
    key = os.urandom(KEY_BYTES)
    location = Location(table="messages", column="content_enc", row_id=ROW)
    blob = aead.encrypt(key, kek_id=1, dek_id=7, location=location, plaintext=b"x")
    sealed = Sealed(blob)
    assert sealed.blob == blob
    assert sealed.dek_id == 7
    assert sealed == Sealed(blob)
    assert sealed != blob
    assert repr(sealed) == f"Sealed(<{len(blob)} bytes>)"


def test_sealed_rejects_non_ciphertext() -> None:
    with pytest.raises(DecryptionError):
        Sealed(b"not a ciphertext")
    with pytest.raises(DecryptionError):
        Sealed(b"")


def test_column_ref_validation() -> None:
    assert _ref(1).dek_id == 1
    with pytest.raises(CryptoError, match="identifier"):
        ColumnRef(table="Messages", column="content_enc", row_id=ROW, dek_id=1)
    with pytest.raises(CryptoError, match="identifier"):
        ColumnRef(table="messages", column="Content_Enc", row_id=ROW, dek_id=1)
    with pytest.raises(CryptoError, match="range"):
        ColumnRef(table="messages", column="content_enc", row_id=ROW, dek_id=0)


def test_composite_row_id_is_deterministic_and_distinct() -> None:
    parent = uuid.uuid4()
    first = composite_row_id(parent, 1)
    assert first == composite_row_id(parent, 1)
    assert first != composite_row_id(parent, 2)
    assert first != composite_row_id(parent, "1")  # int and str parts differ
    assert first != composite_row_id(uuid.uuid4(), 1)


async def test_encrypted_bytes_round_trip(keys: KeyService) -> None:
    dek_id = keys.active_global()
    sealed = await EncryptedBytes.seal(keys, _ref(dek_id), b"\x00binary\x00")
    raw = EncryptedBytes.open(
        keys, table="messages", column="content_enc", row_id=ROW, sealed=sealed
    )
    assert raw == b"\x00binary\x00"


async def test_encrypted_text_round_trip(keys: KeyService) -> None:
    dek_id = keys.active_global()
    sealed = await EncryptedText.seal(keys, _ref(dek_id), "سلام دنیا hello")
    text = EncryptedText.open(
        keys, table="messages", column="content_enc", row_id=ROW, sealed=sealed
    )
    assert text == "سلام دنیا hello"


async def test_encrypted_json_round_trip(keys: KeyService) -> None:
    dek_id = keys.active_global()
    value: JSONValue = {"b": 2, "a": ["x", 1, None, True], "nested": {"k": "v"}}
    sealed = await EncryptedJSON.seal(keys, _ref(dek_id), value)
    opened: JSONValue = EncryptedJSON.open(
        keys, table="messages", column="content_enc", row_id=ROW, sealed=sealed
    )
    assert opened == value


async def test_sealed_value_cannot_move_between_rows(keys: KeyService) -> None:
    dek_id = keys.active_global()
    sealed = await EncryptedText.seal(keys, _ref(dek_id), "row one")
    with pytest.raises(DecryptionError):
        EncryptedText.open(
            keys, table="messages", column="content_enc", row_id=uuid.uuid4(), sealed=sealed
        )


async def test_sealed_value_cannot_move_between_columns(keys: KeyService) -> None:
    dek_id = keys.active_global()
    sealed = await EncryptedText.seal(keys, _ref(dek_id), "column one")
    with pytest.raises(DecryptionError):
        EncryptedText.open(keys, table="messages", column="other_enc", row_id=ROW, sealed=sealed)
