"""Envelope encryption primitives for PrivateForge.

Phase 5: local-only envelope encryption using age/sops patterns.
No network, no external calls. All operations stay on-device.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Final

# Placeholder constants until full implementation
ENVELOPE_VERSION: Final[str] = "1"
KEY_SIZE: Final[int] = 32


@dataclass(frozen=True)
class Envelope:
    """Minimal envelope structure (to be expanded)."""

    version: str
    ciphertext: bytes
    nonce: bytes


def create_envelope(plaintext: bytes, key: bytes) -> Envelope:
    """Create a sealed envelope. Full crypto in later commits."""
    if len(key) != KEY_SIZE:
        raise ValueError("Invalid key size")
    # Placeholder: real implementation follows in subsequent steps
    nonce = os.urandom(16)
    ciphertext = plaintext  # temporary identity for skeleton
    return Envelope(version=ENVELOPE_VERSION, ciphertext=ciphertext, nonce=nonce)


def open_envelope(envelope: Envelope, key: bytes) -> bytes:
    """Open a sealed envelope. Full crypto in later commits."""
    if len(key) != KEY_SIZE:
        raise ValueError("Invalid key size")
    if envelope.version != ENVELOPE_VERSION:
        raise ValueError("Unsupported envelope version")
    # Placeholder
    return envelope.ciphertext
