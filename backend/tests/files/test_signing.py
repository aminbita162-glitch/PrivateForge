"""Signed URL tests (C8 D1): validity, single use, tampering, wrong key."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlparse

import pytest

from app.core.clock import FrozenClock
from app.core.crypto.registry import KeyService
from app.services.files.signing import UrlSigner
from tests.core.crypto.fakes import MemoryKeyStore


async def unlocked_keys() -> KeyService:
    keys = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    return keys


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = await unlocked_keys()
    yield service
    service.lock()


def split(url: str) -> tuple[uuid.UUID, int, str]:
    parsed = urlparse(url)
    file_id = uuid.UUID(parsed.path.rsplit("/", 2)[-2])
    query = parse_qs(parsed.query)
    return file_id, int(query["exp"][0]), query["token"][0]


async def test_signed_url_works_once(keys: KeyService, clock: FrozenClock) -> None:
    signer = UrlSigner(keys, clock)
    file_id = uuid.uuid4()
    first = split(signer.sign(file_id))
    assert signer.verify(*first)
    assert not signer.verify(*first), "a signed URL must be single use"


async def test_signature_is_bound_to_the_file(keys: KeyService, clock: FrozenClock) -> None:
    signer = UrlSigner(keys, clock)
    signed_id, exp, token = split(signer.sign(uuid.uuid4()))
    assert not signer.verify(uuid.uuid4(), exp, token)
    assert signer.verify(signed_id, exp, token)


async def test_tampered_token_fails(keys: KeyService, clock: FrozenClock) -> None:
    signer = UrlSigner(keys, clock)
    file_id, exp, token = split(signer.sign(uuid.uuid4()))
    assert not signer.verify(file_id, exp, token[:-2] + ("AA" if token[-2:] != "AA" else "BB"))


async def test_expired_url_fails(keys: KeyService, clock: FrozenClock) -> None:
    signer = UrlSigner(keys, clock)
    file_id, exp, token = split(signer.sign(uuid.uuid4()))
    clock.advance(61)
    assert not signer.verify(file_id, exp, token)


async def test_future_exp_is_refused(keys: KeyService, clock: FrozenClock) -> None:
    """exp far in the future is not ours: refuse instead of extending trust."""
    signer = UrlSigner(keys, clock)
    file_id, _, token = split(signer.sign(uuid.uuid4()))
    assert not signer.verify(file_id, exp=int(clock.now().timestamp()) + 3600, token=token)


async def test_keys_of_another_unlock_do_not_verify(
    clock: FrozenClock,
) -> None:
    first = await unlocked_keys()
    second = await unlocked_keys()
    signer = UrlSigner(first, clock)
    file_id, exp, token = split(signer.sign(uuid.uuid4()))
    assert not UrlSigner(second, clock).verify(file_id, exp, token)
    first.lock()
    second.lock()
