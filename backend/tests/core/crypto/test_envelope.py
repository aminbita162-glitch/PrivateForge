"""Tests for envelope encryption primitives."""

from __future__ import annotations

import os

from app.core.crypto.envelope import KEY_SIZE, create_envelope, open_envelope


def test_create_and_open_envelope() -> None:
    """Basic round-trip of the skeleton envelope."""
    key = os.urandom(KEY_SIZE)
    plaintext = b"privateforge-test-data"
    envelope = create_envelope(plaintext, key)
    assert envelope.version == "1"
    assert len(envelope.nonce) == 16
    opened = open_envelope(envelope, key)
    assert opened == plaintext


def test_invalid_key_size() -> None:
    """Invalid key length must raise."""
    short_key = b"too-short"
    try:
        create_envelope(b"data", short_key)
        raise AssertionError("should have raised")
    except ValueError:
        pass
