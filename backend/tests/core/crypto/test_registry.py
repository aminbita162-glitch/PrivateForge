"""Key registry service tests (C3, D1/D4): unlock, counters, rotation, shred."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest

from app.core.crypto.aead import KEY_BYTES, CryptoError, DecryptionError, Location
from app.core.crypto.keys import KeysLockedError, UnknownKeyError
from app.core.crypto.registry import (
    ENC_ALARM_THRESHOLD,
    KIND_K_AUDIT,
    AlreadyInitializedError,
    EncryptionLimitError,
    KeyService,
    NotInitializedError,
    RegistryInconsistentError,
    StaleKekError,
    WrongKekError,
)
from tests.core.crypto.fakes import MemoryKeyStore

ROW = uuid.uuid4()
LOC = Location(table="messages", column="content_enc", row_id=ROW)


def _conversation() -> uuid.UUID:
    return uuid.uuid4()


async def test_initialize_creates_the_c3_key_set(store: MemoryKeyStore, kek: bytes) -> None:
    service = KeyService(store)
    kinds = await service.initialize(kek)
    assert kinds == ["KEK_CHECK", "DEK_GLOBAL", "K_AUDIT"]
    rows = await store.registry_rows()
    assert [row.kind for row in rows] == ["KEK_CHECK", "DEK_GLOBAL", "K_AUDIT"]
    assert [row.dek_id for row in rows] == [None, 1, 2]
    assert all(row.kek_id == 1 for row in rows)


async def test_initialize_refuses_a_second_time(store: MemoryKeyStore, kek: bytes) -> None:
    service = KeyService(store)
    await service.initialize(kek)
    with pytest.raises(AlreadyInitializedError):
        await service.initialize(kek)


async def test_initialize_dry_run_writes_nothing(store: MemoryKeyStore, kek: bytes) -> None:
    service = KeyService(store)
    kinds = await service.initialize(kek, dry_run=True)
    assert kinds == ["KEK_CHECK", "DEK_GLOBAL", "K_AUDIT"]
    assert await store.registry_rows() == []


async def test_unlock_detects_a_wrong_kek(store: MemoryKeyStore, kek: bytes) -> None:
    service = KeyService(store)
    with pytest.raises(NotInitializedError):
        await service.unlock(bytearray(kek))
    await service.initialize(kek)
    with pytest.raises(WrongKekError):
        await service.unlock(bytearray(b"w" * KEY_BYTES))


async def test_unlock_loads_global_keys(store: MemoryKeyStore, kek: bytes) -> None:
    service = KeyService(store)
    await service.initialize(kek)
    kek_id = await service.unlock(bytearray(kek))
    assert kek_id == 1
    assert service.unlocked is True
    assert service.active_global() != service.active_global(KIND_K_AUDIT)
    plaintext = b"content value"
    blob = await service.seal(
        dek_id=service.active_global(),
        table=LOC.table,
        column=LOC.column,
        row_id=ROW,
        plaintext=plaintext,
    )
    assert service.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=blob) == plaintext


async def test_unlock_with_wrong_kek_leaves_service_locked(
    store: MemoryKeyStore, kek: bytes
) -> None:
    service = KeyService(store)
    await service.initialize(kek)
    with pytest.raises(WrongKekError):
        await service.unlock(bytearray(b"w" * KEY_BYTES))
    assert service.unlocked is False


async def test_open_with_unknown_dek_id_fails(keys: KeyService) -> None:
    with pytest.raises(DecryptionError):
        keys.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=b"\x01" * 45)


async def test_seal_requires_a_loaded_key(keys: KeyService) -> None:
    with pytest.raises(UnknownKeyError):
        await keys.seal(dek_id=999, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"x")


async def test_conversation_keys_versions(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    conversation = _conversation()
    dek_id = await keys.conversation_dek(conversation)
    assert dek_id == keys.active_global(KIND_K_AUDIT) + 1  # shared id sequence
    assert keys.key_version_of(dek_id) == 1
    rows = await store.conversation_keys(conversation)
    assert [row.key_version for row in rows] == [1]
    assert rows[0].retired is False

    # second conversation gets its own key
    other = await keys.conversation_dek(_conversation())
    assert other != dek_id

    # reload from the store keeps the active key
    again = await keys.conversation_dek(conversation)
    assert again == dek_id


async def test_conversation_rotation_keeps_old_versions_readable(
    keys: KeyService,
) -> None:
    conversation = _conversation()
    old = await keys.conversation_dek(conversation)
    blob = await keys.seal(
        dek_id=old, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"history"
    )
    new = await keys.rotate_conversation(conversation)
    assert new is not None
    assert new != old
    assert keys.key_version_of(new) == 2
    # multi-version read: the old ciphertext still opens, new writes use v2
    assert keys.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=blob) == b"history"
    fresh = await keys.seal(
        dek_id=await keys.conversation_dek(conversation),
        table=LOC.table,
        column=LOC.column,
        row_id=ROW,
        plaintext=b"present",
    )
    assert keys.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=fresh) == b"present"


async def test_conversation_rotation_dry_run_changes_nothing(keys: KeyService) -> None:
    conversation = _conversation()
    old = await keys.conversation_dek(conversation)
    assert await keys.rotate_conversation(conversation, dry_run=True) is None
    assert await keys.conversation_dek(conversation) == old


async def test_rotate_conversation_without_keys_raises(keys: KeyService) -> None:
    with pytest.raises(UnknownKeyError):
        await keys.rotate_conversation(_conversation())


async def test_crypto_shred_forgets_purged_conversations(keys: KeyService) -> None:
    """After the cascade delete, no live key can open captured ciphertext."""
    conversation = _conversation()
    dek_id = await keys.conversation_dek(conversation)
    blob = await keys.seal(
        dek_id=dek_id, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"gone soon"
    )
    assert keys.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=blob) == b"gone soon"
    # the database cascade removes conversation_keys; the service drops the DEKs
    assert isinstance(keys.store, MemoryKeyStore)
    await keys.store.drop_conversation(conversation)
    keys.forget_conversation(conversation)
    with pytest.raises(DecryptionError):
        keys.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=blob)
    with pytest.raises(UnknownKeyError):
        keys.ring.key(dek_id)


async def test_enc_count_alarm_at_injectable_threshold(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store, alarm_threshold=3, flush_every=1000)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    dek_id = keys.active_global()
    for index in range(3):
        await keys.seal(
            dek_id=dek_id,
            table=LOC.table,
            column=LOC.column,
            row_id=ROW,
            plaintext=b"x" * index,
        )
    assert keys.use_count(dek_id) == 3
    with pytest.raises(EncryptionLimitError):
        await keys.seal(
            dek_id=dek_id, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"one more"
        )
    assert keys.use_count(dek_id) == 3


async def test_counters_flush_at_interval_and_on_demand(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store, alarm_threshold=100, flush_every=2)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    dek_id = keys.active_global()
    await keys.seal(dek_id=dek_id, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"a")
    rows = [row for row in await store.registry_rows() if row.dek_id == dek_id]
    assert rows[0].enc_count == 0  # not yet at the flush interval
    await keys.seal(dek_id=dek_id, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"b")
    rows = [row for row in await store.registry_rows() if row.dek_id == dek_id]
    assert rows[0].enc_count == 2  # flushed at the interval
    await keys.seal(dek_id=dek_id, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"c")
    rows = [row for row in await store.registry_rows() if row.dek_id == dek_id]
    assert rows[0].enc_count == 2
    await keys.flush_counts(force=True)
    rows = [row for row in await store.registry_rows() if row.dek_id == dek_id]
    assert rows[0].enc_count == 3


async def test_count_use_counts_k_audit_hmacs(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store, alarm_threshold=2, flush_every=1)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    audit = keys.active_global(KIND_K_AUDIT)
    await keys.count_use(audit)
    await keys.count_use(audit)
    with pytest.raises(EncryptionLimitError):
        await keys.count_use(audit)
    with pytest.raises(UnknownKeyError):
        await keys.count_use(4242)


async def test_lock_forgets_everything(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    dek_id = keys.active_global()
    keys.lock()
    assert keys.unlocked is False
    with pytest.raises(KeysLockedError):
        keys.ring.key(dek_id)
    with pytest.raises(KeysLockedError):
        keys.active_global()


async def test_rotate_global_keeps_old_generation_readable(keys: KeyService) -> None:
    old = keys.active_global()
    blob = await keys.seal(
        dek_id=old, table=LOC.table, column=LOC.column, row_id=ROW, plaintext=b"v1 data"
    )
    new = await keys.rotate_global()
    assert new is not None
    assert new != old
    assert keys.active_global() == new
    # old rows still decrypt (retired key loaded at unlock; reads support all versions)
    assert keys.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=blob) == b"v1 data"


async def test_rotate_global_dry_run(keys: KeyService) -> None:
    old = keys.active_global()
    assert await keys.rotate_global(dry_run=True) is None
    assert keys.active_global() == old


async def test_rotate_global_rejects_unknown_kind(keys: KeyService) -> None:
    with pytest.raises(ValueError, match="kind must be"):
        await keys.rotate_global("KEK_CHECK")


async def test_reencrypt_target_follows_families(keys: KeyService) -> None:
    conversation = _conversation()
    conversation_dek = await keys.conversation_dek(conversation)
    assert keys.reencrypt_target(conversation_dek) == conversation_dek
    rotated = await keys.rotate_conversation(conversation)
    assert rotated is not None
    assert keys.reencrypt_target(conversation_dek) == rotated
    global_old = keys.active_global()
    global_new = await keys.rotate_global()
    assert global_new is not None
    assert keys.reencrypt_target(global_old) == global_new
    with pytest.raises(UnknownKeyError):
        keys.reencrypt_target(4242)


async def test_rotate_kek_rewraps_everything(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    conversation = _conversation()
    conversation_dek = await keys.conversation_dek(conversation)
    blob = await keys.seal(
        dek_id=conversation_dek,
        table=LOC.table,
        column=LOC.column,
        row_id=ROW,
        plaintext=b"across keks",
    )
    global_old = keys.active_global()
    new_kek = bytearray(b"n" * KEY_BYTES)
    plan = await keys.rotate_kek(bytes(new_kek))
    assert plan.old_kek_id == 1
    assert plan.new_kek_id == 2
    assert plan.registry_keys == 2  # DEK_GLOBAL + K_AUDIT
    assert plan.conversation_keys == 1
    # the ring now holds the new KEK; conversation keys reload lazily (C3)
    assert keys.unlocked is True
    assert keys.ring.kek_id == 2
    assert await keys.conversation_dek(conversation) == conversation_dek
    assert keys.open(table=LOC.table, column=LOC.column, row_id=ROW, blob=blob) == b"across keks"
    assert keys.active_global() == global_old  # same dek ids, re-wrapped
    rows = await store.registry_rows()
    live = [row.kek_id for row in rows if not row.retired]
    assert live == [2, 2, 2]  # new check + both re-wrapped global keys
    assert [row.kek_id for row in rows if row.kind == "KEK_CHECK"] == [1, 2]
    # the old KEK can no longer unlock
    stale = KeyService(store)
    with pytest.raises(WrongKekError):
        await stale.unlock(bytearray(kek))


async def test_rotate_kek_dry_run_keeps_the_old_kek(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    plan = await keys.rotate_kek(b"n" * KEY_BYTES, dry_run=True)
    assert plan.new_kek_id == 2
    assert keys.ring.kek_id == 1
    rows = await store.registry_rows()
    assert [row.kek_id for row in rows] == [1, 1, 1]


async def test_rotate_kek_refuses_bad_targets(store: MemoryKeyStore, kek: bytes) -> None:
    keys = KeyService(store)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    with pytest.raises(CryptoError):
        await keys.rotate_kek(b"n" * KEY_BYTES, new_kek_id=1)  # same id
    with pytest.raises(CryptoError):
        await keys.rotate_kek(b"short")  # wrong length


async def test_rotation_refuses_a_stale_plan(store: MemoryKeyStore, kek: bytes) -> None:
    """A plan that misses keys added after it was made is refused, not applied."""
    keys = KeyService(store)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    with pytest.raises(RegistryInconsistentError):
        # the plan maps no keys at all while the registry holds two
        await store.apply_kek_rotation(
            old_kek_id=1,
            new_kek_id=2,
            new_check=b"not-used",
            registry_wrapped={},
            conversation_wrapped={},
        )
    rows = await store.registry_rows()
    assert [row.kek_id for row in rows] == [1, 1, 1]  # nothing changed


async def test_stale_kek_cannot_add_conversation_keys(store: MemoryKeyStore, kek: bytes) -> None:
    """After rotate-kek, a process holding the old KEK is refused (StaleKekError)."""
    keys = KeyService(store)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    stale = KeyService(store)
    await stale.unlock(bytearray(kek))
    await keys.rotate_kek(b"n" * KEY_BYTES)
    with pytest.raises(StaleKekError):
        await stale.conversation_dek(_conversation())


async def test_load_conversation_detects_stale_rows(keys: KeyService) -> None:
    conversation = _conversation()
    await keys.conversation_dek(conversation)
    assert isinstance(keys.store, MemoryKeyStore)
    rows = await keys.store.conversation_keys(conversation)
    tampered = [replace(row, kek_id=row.kek_id + 5) for row in rows]
    keys.store._conversations[conversation] = tampered  # fault injection
    keys.forget_conversation(conversation)
    with pytest.raises(StaleKekError):
        await keys.load_conversation(conversation)


async def test_registry_inconsistency_is_detected(store: MemoryKeyStore, kek: bytes) -> None:
    service = KeyService(store)
    await service.initialize(kek)
    rows = await store.registry_rows()
    store._registry = [row for row in rows if row.kind != KIND_K_AUDIT]
    with pytest.raises(RegistryInconsistentError):
        await service.unlock(bytearray(kek))


def test_default_alarm_threshold_is_2_pow_30() -> None:
    assert ENC_ALARM_THRESHOLD == 2**30
