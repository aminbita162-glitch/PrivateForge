"""Fixtures of the privacy services."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest

from app.core.crypto.registry import KeyService
from tests.core.crypto.fakes import MemoryKeyStore


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()
