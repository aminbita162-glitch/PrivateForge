"""Constant-time comparison helper tests (R-065)."""

from __future__ import annotations

from app.core.crypto.compare import secure_compare


def test_bytes_equality() -> None:
    assert secure_compare(b"abcdef", b"abcdef") is True
    assert secure_compare(b"abcdef", b"abcdeg") is False
    assert secure_compare(b"abc", b"abcd") is False
    assert secure_compare(b"", b"") is True


def test_bytearray_inputs() -> None:
    assert secure_compare(bytearray(b"abcdef"), b"abcdef") is True
    assert secure_compare(b"abcdef", bytearray(b"abcdef")) is True


def test_str_equality() -> None:
    assert secure_compare("کار", "کار") is True
    assert secure_compare("same", "same") is True
    assert secure_compare("same", "other") is False


def test_mixed_types_are_never_equal() -> None:
    """bytes and str are never equal: no implicit encoding choice at call sites."""
    assert secure_compare(b"abcdef", "abcdef") is False
    assert secure_compare("abcdef", b"abcdef") is False
