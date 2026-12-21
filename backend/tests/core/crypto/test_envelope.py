"""Tests for envelope encryption primitives."""

from __future__ import annotations

import os

from app.core.crypto.envelope import ENVELOPE_VERSION, KEY_SIZE, create_envelope, open_envelope


def test_create_and_open_envelope() -> None:
    """Basic round-trip of the skeleton envelope."""
    key = os.urandom(KEY_SIZE)
    plaintext = b"privateforge-test-data"
    envelope = create_envelope(plaintext, key)
    assert envelope.version == ENVELOPE_VERSION
    assert len(envelope.nonce) == 16
    opened = open_envelope(envelope, key)
    assert opened == plaintext


def test_invalid_key_size_create() -> None:
    """Invalid key length on create must raise."""
    short_key = b"too-short"
    raised = False
    try:
        create_envelope(b"data", short_key)
    except ValueError:
        raised = True
    assert raised


def test_invalid_key_size_open() -> None:
    """Invalid key length on open must raise."""
    key = os.urandom(KEY_SIZE)
    envelope = create_envelope(b"data", key)
    short_key = b"too-short"
    raised = False
    try:
        open_envelope(envelope, short_key)
    except ValueError:
        raised = True
    assert raised


def test_unsupported_version() -> None:
    """Unsupported version must raise."""
    key = os.urandom(KEY_SIZE)
    envelope = create_envelope(b"data", key)
    # mutate version for test
    bad = type(envelope)(version="99", ciphertext=envelope.ciphertext, nonce=envelope.nonce)
    raised = False
    try:
        open_envelope(bad, key)
    except ValueError:
        raised = True
    assert raised
