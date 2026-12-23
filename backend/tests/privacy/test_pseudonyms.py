"""Stable, encrypted and race-free placeholders of a conversation (Phase 10 D2)."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest

from app.core.crypto.columns import ColumnRef, EncryptedText, composite_row_id
from app.core.crypto.registry import KeyService
from app.services.privacy.pseudonyms import (
    PseudonymBook,
    PseudonymConflictError,
    PseudonymRow,
    PseudonymService,
)
from tests.core.crypto.fakes import MemoryKeyStore
from tests.privacy.fakes import MemoryPseudonymStore

ONE = uuid.UUID(int=1)
TWO = uuid.UUID(int=2)


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()


async def number(
    service: PseudonymService, value: str, kind: str = "PERSON", conversation: uuid.UUID = ONE
) -> str:
    text, _ = await service.apply(conversation, lambda book: book.placeholder(kind, value))
    return text


async def test_numbers_are_stable_per_kind_and_conversation(keys: KeyService) -> None:
    store = MemoryPseudonymStore()
    service = PseudonymService(store, keys)
    assert await number(service, "Sara") == "<PERSON_1>"
    assert await number(service, "Omid") == "<PERSON_2>"
    assert await number(service, "Sara", "ORG") == "<ORG_1>"
    assert await number(service, "Omid", conversation=TWO) == "<PERSON_1>"
    # A new service (restart) reads the same mapping back.
    again = PseudonymService(store, keys)
    assert await number(again, "Sara") == "<PERSON_1>"
    assert await number(again, "Neda") == "<PERSON_3>"
    book = await again.book(ONE)
    assert book.original("<PERSON_2>") == "Omid"
    assert book.original("<PERSON_9>") is None


async def test_values_are_stored_encrypted_and_never_shown(keys: KeyService) -> None:
    store = MemoryPseudonymStore()
    service = PseudonymService(store, keys)
    await number(service, "Sara Example")
    (row,) = store.rows.values()
    assert b"Sara" not in row.original_enc.blob
    assert "Sara" not in repr(await service.book(ONE)) + repr(row)


async def test_parallel_requests_never_share_a_number(keys: KeyService) -> None:
    store = MemoryPseudonymStore()
    service = PseudonymService(store, keys)
    values = [f"person {n % 10}" for n in range(40)]
    found = await asyncio.gather(*(number(service, value) for value in values))
    assert len(store.rows) == len(set(found)) == 10
    book = await service.book(ONE)
    assert [book.original(item) for item in found] == values


async def test_a_number_taken_by_another_process_is_not_reused(keys: KeyService) -> None:
    store = MemoryPseudonymStore()
    service = PseudonymService(store, keys)
    dek_id = await keys.conversation_dek(ONE)
    row_id = composite_row_id(ONE, "<PERSON_1>")
    sealed = await EncryptedText.seal(
        keys, ColumnRef("pseudonym_map", "original_enc", row_id, dek_id), "Rival"
    )
    store.rivals.append((ONE, PseudonymRow("<PERSON_1>", "PERSON", sealed)))
    assert await number(service, "Sara") == "<PERSON_2>"
    assert await number(service, "Rival") == "<PERSON_1>"


async def test_endless_conflicts_fail_closed(keys: KeyService) -> None:
    store = MemoryPseudonymStore()
    store.always_busy = True
    with pytest.raises(PseudonymConflictError):
        await number(PseudonymService(store, keys), "Sara")
    assert not store.rows


def test_an_unknown_kind_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown placeholder kind"):
        PseudonymBook().placeholder("SECRET", "x")
