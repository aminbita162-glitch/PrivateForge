"""Tests for crypto package exports."""

from __future__ import annotations

from app.core.crypto import ENVELOPE_VERSION, KEY_SIZE, Envelope, create_envelope, open_envelope


def test_exports_available() -> None:
    """Public symbols must be importable from the package."""
    assert ENVELOPE_VERSION == "1"
    assert KEY_SIZE == 32
    assert Envelope is not None
    assert callable(create_envelope)
    assert callable(open_envelope)
