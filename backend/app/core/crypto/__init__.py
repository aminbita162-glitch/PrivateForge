"""Cryptographic primitives for PrivateForge (C3, Phase 5).

Modules: aead (self-describing AES-256-GCM format), keys (KEK derivation,
kek.meta, in-memory key ring), registry (key service, counters, rotation),
stream (chunked file encryption), columns (Sealed values for the data layer),
compare (constant-time equality), unlock (unix-socket unlock, key manager).
"""

__all__ = [
    "aead",
    "columns",
    "compare",
    "keys",
    "registry",
    "stream",
    "unlock",
]
