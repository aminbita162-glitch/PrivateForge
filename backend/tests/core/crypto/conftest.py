"""Fixtures of the crypto unit tests (Phase 5 D4)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Final

import pytest

from app.core.crypto.keys import Argon2Params, KekMetaEntry, new_meta_entry
from app.core.crypto.registry import KeyService
from tests.core.crypto.fakes import MemoryKeyStore

#: Fixed Argon2 parameters for unit tests (reduced; production refuses them).
UNIT_PARAMS: Final = Argon2Params(memory_kib=8, time_cost=1, parallelism=1)


@pytest.fixture
def kek() -> bytes:
    return os.urandom(32)


@pytest.fixture
def store() -> MemoryKeyStore:
    return MemoryKeyStore()


@pytest.fixture
async def keys(store: MemoryKeyStore, kek: bytes) -> AsyncIterator[KeyService]:
    """An unlocked service with the global keys loaded (counters injectable)."""
    service = KeyService(store)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()


@pytest.fixture
def meta_entry() -> KekMetaEntry:
    """A kek.meta entry with unit-test Argon2 parameters (allow_test_params)."""
    return new_meta_entry(1, UNIT_PARAMS, keyfile=False)
