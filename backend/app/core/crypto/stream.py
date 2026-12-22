"""Chunked AES-256-GCM file encryption (C3): 64 KiB frames, framed AAD.

Stream layout: [ver:1B][kek_id:2B][dek_id:4B] then frames; each frame is
[nonce:12B][ciphertext][tag:16B] of at most FRAME_BYTES plaintext. Frame AAD is
the C3 column AAD (ver || table || column || row_id || dek_id) followed by the
frame index (8B) and the final-frame flag (1B), so dropping, reordering,
truncating at a frame boundary or appending frames fails authentication. A
plaintext that is a multiple of FRAME_BYTES ends with an empty final frame.

Decryption yields authenticated frames one by one; completeness is only known at
the end, so callers write the output to a temporary location and keep it only
when the iterator finished without DecryptionError.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable, Iterator
from typing import Final

from app.core.crypto import aead
from app.core.crypto.aead import HEADER_BYTES, NONCE_BYTES, TAG_BYTES, DecryptionError, Location

#: Plaintext bytes per frame (C3).
FRAME_BYTES: Final = 64 * 1024
#: Encrypted size of a full frame.
SEALED_FRAME_BYTES: Final = NONCE_BYTES + FRAME_BYTES + TAG_BYTES
_HEADER: Final = struct.Struct(">BHI")


def frame_aad(base: bytes, index: int, *, final: bool) -> bytes:
    """Column AAD + frame index (8B) + final flag (1B)."""
    return base + index.to_bytes(8, "big") + (b"\x01" if final else b"\x00")


def _rechunk(chunks: Iterable[bytes]) -> Iterator[bytes]:
    """Re-cut arbitrary input chunks into FRAME_BYTES pieces (last may be short)."""
    buffer = bytearray()
    for chunk in chunks:
        buffer += chunk
        while len(buffer) >= FRAME_BYTES:
            yield bytes(buffer[:FRAME_BYTES])
            del buffer[:FRAME_BYTES]
    yield bytes(buffer)


def encrypt_stream(
    key: bytes, *, kek_id: int, dek_id: int, location: Location, chunks: Iterable[bytes]
) -> Iterator[bytes]:
    """Yield the header, then one sealed frame per FRAME_BYTES of plaintext."""
    base = aead.build_aad(location, dek_id)
    yield aead.pack_header(kek_id, dek_id)
    # _rechunk yields full frames, then exactly one shorter (possibly empty) tail.
    for index, piece in enumerate(_rechunk(chunks)):
        final = len(piece) < FRAME_BYTES
        yield aead.seal_with_aad(key, frame_aad(base, index, final=final), piece)


def _read_exact(read: Callable[[int], bytes], size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        piece = read(size - len(data))
        if not piece:
            break
        data += piece
    return bytes(data)


def stream_dek_id(header: bytes) -> int:
    """dek_id named by a stream header (to select the key before decrypting)."""
    if len(header) != HEADER_BYTES:
        raise DecryptionError
    version, kek_id, dek_id = _HEADER.unpack(header)
    if version != aead.VERSION or kek_id < 1 or not 1 <= dek_id <= aead.MAX_DEK_ID:
        raise DecryptionError
    return int(dek_id)


def decrypt_stream(
    key: bytes, *, location: Location, read: Callable[[int], bytes]
) -> Iterator[bytes]:
    """Yield authenticated plaintext frames; DecryptionError on any tampering.

    `read(n)` returns up to n bytes (b"" at end), e.g. a binary file's read.
    """
    dek_id = stream_dek_id(_read_exact(read, HEADER_BYTES))
    base = aead.build_aad(location, dek_id)
    index = 0
    current = _read_exact(read, SEALED_FRAME_BYTES)
    while True:
        if len(current) < NONCE_BYTES + TAG_BYTES:
            raise DecryptionError
        following = b""
        if len(current) == SEALED_FRAME_BYTES:
            following = _read_exact(read, SEALED_FRAME_BYTES)
        final = not following
        plaintext = aead.open_with_aad(key, frame_aad(base, index, final=final), current)
        if final and read(1):
            raise DecryptionError
        yield plaintext
        if final:
            return
        current = following
        index += 1
