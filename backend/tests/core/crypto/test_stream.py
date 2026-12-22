"""Chunked file encryption tests (C3, D4): framing, truncation, reordering."""

from __future__ import annotations

import io
import os
import uuid
from collections.abc import Callable, Iterator

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.crypto.aead import HEADER_BYTES, KEY_BYTES, DecryptionError, Location
from app.core.crypto.stream import (
    FRAME_BYTES,
    SEALED_FRAME_BYTES,
    decrypt_stream,
    encrypt_stream,
    frame_aad,
    stream_dek_id,
)

ROW = uuid.uuid4()
LOC = Location(table="files", column="bytes", row_id=ROW)


def _key() -> bytes:
    return os.urandom(KEY_BYTES)


def _run(generator: Iterator[bytes]) -> bytes:
    return b"".join(generator)


def _reader(data: bytes) -> Callable[[int], bytes]:
    stream = io.BytesIO(data)

    def read(size: int) -> bytes:
        return stream.read(size)

    return read


def _frames(blob: bytes) -> list[bytes]:
    body = blob[HEADER_BYTES:]
    return [body[i : i + SEALED_FRAME_BYTES] for i in range(0, len(body), SEALED_FRAME_BYTES)]


def test_frame_aad_binds_index_and_final_flag() -> None:
    base = b"base"
    assert frame_aad(base, 0, final=False) != frame_aad(base, 1, final=False)
    assert frame_aad(base, 0, final=False) != frame_aad(base, 0, final=True)
    assert frame_aad(base, 5, final=True).endswith(b"\x01")
    assert frame_aad(base, 5, final=False).endswith(b"\x00")


def test_stream_round_trip_single_frame() -> None:
    key = _key()
    plaintext = os.urandom(1000)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    assert stream_dek_id(blob[:HEADER_BYTES]) == 3
    assert b"".join(decrypt_stream(key, location=LOC, read=_reader(blob))) == plaintext


def test_stream_round_trip_multiple_frames() -> None:
    key = _key()
    plaintext = os.urandom(FRAME_BYTES * 2 + 100)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    frames = _frames(blob)
    assert len(frames) == 3  # two full frames plus the short tail
    assert b"".join(decrypt_stream(key, location=LOC, read=_reader(blob))) == plaintext


def test_stream_round_trip_exact_multiple_ends_with_empty_final_frame() -> None:
    key = _key()
    plaintext = os.urandom(FRAME_BYTES * 2)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    frames = _frames(blob)
    assert len(frames) == 3  # frame 2 is the empty final frame
    assert len(frames[2]) == 12 + 0 + 16
    assert b"".join(decrypt_stream(key, location=LOC, read=_reader(blob))) == plaintext


def test_empty_stream_round_trip() -> None:
    key = _key()
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[b""]))
    assert b"".join(decrypt_stream(key, location=LOC, read=_reader(blob))) == b""


def test_truncated_stream_fails() -> None:
    key = _key()
    plaintext = os.urandom(FRAME_BYTES * 2 + 100)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    cut = blob[: len(blob) - SEALED_FRAME_BYTES]  # drop the final frame
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(key, location=LOC, read=_reader(cut)))


def test_dropped_middle_frame_fails() -> None:
    key = _key()
    plaintext = os.urandom(FRAME_BYTES * 3)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    frames = _frames(blob)
    mangled = blob[:HEADER_BYTES] + frames[0] + frames[2]
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(key, location=LOC, read=_reader(mangled)))


def test_reordered_frames_fail() -> None:
    key = _key()
    plaintext = os.urandom(FRAME_BYTES * 2 + 5)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    frames = _frames(blob)
    mangled = blob[:HEADER_BYTES] + frames[1] + frames[0] + frames[2]
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(key, location=LOC, read=_reader(mangled)))


def test_appended_frame_after_final_fails() -> None:
    key = _key()
    plaintext = os.urandom(100)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    extra_frame = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[b"extra"]))[
        HEADER_BYTES:
    ]
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(key, location=LOC, read=_reader(blob + extra_frame)))


def test_flipped_bit_inside_a_frame_fails() -> None:
    key = _key()
    plaintext = os.urandom(FRAME_BYTES + 7)
    blob = bytearray(
        _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    )
    blob[HEADER_BYTES + 20] ^= 0x01
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(key, location=LOC, read=_reader(bytes(blob))))


def test_wrong_key_or_location_fails() -> None:
    key = _key()
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[b"payload"]))
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(_key(), location=LOC, read=_reader(blob)))
    other = Location(table="files", column="bytes", row_id=uuid.uuid4())
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(key, location=other, read=_reader(blob)))


def test_short_header_fails() -> None:
    with pytest.raises(DecryptionError):
        stream_dek_id(b"\x01\x00")
    key = _key()
    with pytest.raises(DecryptionError):
        b"".join(decrypt_stream(key, location=LOC, read=_reader(b"\x01\x00")))


@given(chunks=st.lists(st.binary(max_size=400), max_size=12))
def test_chunk_boundaries_do_not_matter_property(chunks: list[bytes]) -> None:
    """Any input split re-cut into 64 KiB frames decrypts to the same bytes."""
    key = _key()
    plaintext = b"".join(chunks)
    blob = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=chunks))
    assert b"".join(decrypt_stream(key, location=LOC, read=_reader(blob))) == plaintext
    # chunk boundaries do not change the plaintext; nonces differ per encryption
    single = _run(encrypt_stream(key, kek_id=1, dek_id=3, location=LOC, chunks=[plaintext]))
    assert b"".join(decrypt_stream(key, location=LOC, read=_reader(single))) == plaintext
