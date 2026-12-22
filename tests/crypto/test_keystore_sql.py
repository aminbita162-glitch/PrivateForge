"""SqlKeyStore, rotation, shred and the re-encryption passes on a real database.

Covers the parts of Phase 5 D1-D4 that need PostgreSQL: the key_registry and
conversation_keys SQL, the OVERRIDING SYSTEM VALUE identity, the FOR SHARE/FOR
UPDATE KEK guards, cascade-based crypto-shred (G33 prerequisite) and the
pfctl rekey / rotate-dek passes over real rows.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import StatementError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.crypto.aead import KEY_BYTES, DecryptionError
from app.core.crypto.columns import ColumnRef, EncryptedText
from app.core.crypto.registry import (
    EncryptionLimitError,
    KeyService,
    StaleKekError,
    WrongKekError,
)
from app.db.encrypted import RekeyRequest, reencrypt, rekey
from app.db.keystore import SqlKeyStore
from app.db.models import Conversation, Message, User
from app.db.pgtypes import PlaintextRefusedError
from app.db.uuid7 import new_id

Cleanup = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class Scratch:
    """One synthetic user with one synthetic conversation."""

    user_id: UUID
    conversation_id: UUID


@pytest_asyncio.fixture
async def scratch(session: AsyncSession, cleanup: Cleanup) -> AsyncIterator[Scratch]:
    """A synthetic user and conversation; rows removed at teardown."""
    user_id = new_id()
    session.add(
        User(
            id=user_id,
            email=f"u{user_id.hex}@test.invalid",
            password_hash="x" * 32,
            role="user",
        )
    )
    await session.commit()  # the user row must exist before its conversation
    conversation_id = new_id()
    session.add(Conversation(id=conversation_id, user_id=user_id, sensitivity="SENSITIVE"))
    await session.commit()
    cleanup("DELETE FROM users WHERE id = :u", {"u": user_id})
    cleanup("DELETE FROM conversations WHERE id = :c", {"c": conversation_id})
    yield Scratch(user_id=user_id, conversation_id=conversation_id)


async def seal_message(
    session: AsyncSession,
    keys: KeyService,
    conversation_id: UUID,
    content: str,
    *,
    branch_index: int = 0,
) -> tuple[UUID, bytes]:
    """Insert one message whose content_enc is sealed by the service."""
    message_id = new_id()
    dek_id = await keys.conversation_dek(conversation_id)
    sealed = await EncryptedText.seal(
        keys,
        ColumnRef(table="messages", column="content_enc", row_id=message_id, dek_id=dek_id),
        content,
    )
    session.add(
        Message(
            id=message_id,
            conversation_id=conversation_id,
            branch_index=branch_index,
            role="user",
            content_enc=sealed,
            key_version=keys.key_version_of(dek_id),
            status="CREATED",
        )
    )
    await session.commit()
    return message_id, sealed.blob


async def test_round_trip_through_sql_registry(
    session: AsyncSession, keys: KeyService, scratch: Scratch
) -> None:
    """Content sealed via the service appears as ciphertext in the raw column."""
    content = "synthetic message body"
    message_id, blob = await seal_message(session, keys, scratch.conversation_id, content)
    raw = bytes(
        (
            await session.execute(
                text("SELECT content_enc FROM messages WHERE id = :m"), {"m": message_id}
            )
        ).scalar_one()
    )
    assert raw == blob
    assert content.encode("utf-8") not in raw
    opened = keys.open(table="messages", column="content_enc", row_id=message_id, blob=raw)
    assert opened.decode("utf-8") == content


async def test_plaintext_is_refused_at_bind_time(
    session: AsyncSession, keys: KeyService, scratch: Scratch
) -> None:
    """No raw bytes can reach a *_enc column through the ORM (D3)."""
    await keys.conversation_dek(scratch.conversation_id)
    session.add(
        Message(
            id=new_id(),
            conversation_id=scratch.conversation_id,
            role="user",
            content_enc=b"raw plaintext",  # refused at bind time, not statically
            key_version=1,
            status="CREATED",
        )
    )
    with pytest.raises(StatementError) as excinfo:
        await session.commit()
    assert isinstance(excinfo.value.orig, PlaintextRefusedError)
    await session.rollback()


async def test_conversation_rotation_keeps_both_versions(
    session: AsyncSession, keys: KeyService, scratch: Scratch
) -> None:
    old_id, old_blob = await seal_message(
        session, keys, scratch.conversation_id, "version one", branch_index=0
    )
    await keys.rotate_conversation(scratch.conversation_id)
    new_id, new_blob = await seal_message(
        session, keys, scratch.conversation_id, "version two", branch_index=1
    )
    versions = (
        await session.execute(
            text("SELECT key_version FROM messages WHERE id IN (:a, :b)"),
            {"a": old_id, "b": new_id},
        )
    ).scalars()
    assert sorted(versions) == [1, 2]
    assert keys.open(table="messages", column="content_enc", row_id=old_id, blob=old_blob)
    assert keys.open(table="messages", column="content_enc", row_id=new_id, blob=new_blob)


async def test_crypto_shred_after_conversation_delete(
    session: AsyncSession,
    store: SqlKeyStore,
    kek: bytes,
    keys: KeyService,
    scratch: Scratch,
) -> None:
    """Deleting the conversation cascades its DEKs: captured ciphertext dies."""
    message_id, blob = await seal_message(session, keys, scratch.conversation_id, "shred me")
    assert (
        keys.open(table="messages", column="content_enc", row_id=message_id, blob=blob)
        == b"shred me"
    )
    await session.execute(
        text("DELETE FROM conversations WHERE id = :c"), {"c": scratch.conversation_id}
    )
    await session.commit()
    remaining = (await session.execute(text("SELECT count(*) FROM conversation_keys"))).scalar_one()
    assert remaining == 0
    # a fresh process (new service, same KEK) cannot decrypt the captured blob
    fresh = KeyService(store)
    await fresh.unlock(bytearray(kek))
    await fresh.load_all_conversations()
    with pytest.raises(DecryptionError):
        fresh.open(table="messages", column="content_enc", row_id=message_id, blob=blob)
    fresh.lock()


async def test_rotate_kek_on_sql_rows(
    session: AsyncSession,
    store: SqlKeyStore,
    kek: bytes,
    keys: KeyService,
    scratch: Scratch,
) -> None:
    new_kek = os.urandom(KEY_BYTES)
    message_id, blob = await seal_message(session, keys, scratch.conversation_id, "across keks")
    plan = await keys.rotate_kek(new_kek)
    assert plan.conversation_keys == 1
    rows = (
        await session.execute(text("SELECT kek_id, retired_at IS NULL FROM conversation_keys"))
    ).all()
    assert rows == [(plan.new_kek_id, True)]
    # a fresh service with the new KEK reads everything (lazy conversation load)
    fresh = KeyService(store)
    await fresh.unlock(bytearray(new_kek))
    await fresh.load_all_conversations()
    assert fresh.open(table="messages", column="content_enc", row_id=message_id, blob=blob)
    stale = KeyService(store)
    with pytest.raises(WrongKekError):
        await stale.unlock(bytearray(kek))


async def test_stale_unlocked_service_cannot_add_keys(
    keys: KeyService, store: SqlKeyStore, kek: bytes, scratch: Scratch
) -> None:
    """A process holding the pre-rotation KEK is refused (FOR SHARE guard)."""
    stale = KeyService(store)
    await stale.unlock(bytearray(kek))
    await keys.rotate_kek(os.urandom(KEY_BYTES))
    with pytest.raises(StaleKekError):
        await stale.conversation_dek(scratch.conversation_id)


async def test_enc_count_persistence_keeps_the_maximum(
    store: SqlKeyStore, keys: KeyService
) -> None:
    audit = keys.active_global("K_AUDIT")
    await keys.count_use(audit)
    await keys.flush_counts(force=True)
    row = next(r for r in await store.registry_rows() if r.dek_id == audit)
    assert row.enc_count == 1
    # a stale counter flush (lower value) cannot move the persisted count back
    await store.set_enc_counts({audit: 0})
    row = next(r for r in await store.registry_rows() if r.dek_id == audit)
    assert row.enc_count == 1


async def test_alarm_threshold_blocks_writes(
    keys: KeyService, store: SqlKeyStore, kek: bytes, scratch: Scratch
) -> None:
    """The counted keys (DEK_global, K_AUDIT) refuse use at the threshold (C3)."""
    await keys.conversation_dek(scratch.conversation_id)  # keep the fixture's registry active
    keys.lock()
    limited = KeyService(store, alarm_threshold=1)
    await limited.unlock(bytearray(kek))
    dek_id = limited.active_global()
    row_id = new_id()
    await limited.seal(
        dek_id=dek_id,
        table="memory_items",
        column="content_enc",
        row_id=row_id,
        plaintext=b"first",
    )
    with pytest.raises(EncryptionLimitError):
        await limited.seal(
            dek_id=dek_id,
            table="memory_items",
            column="content_enc",
            row_id=row_id,
            plaintext=b"second",
        )
    limited.lock()


async def test_rekey_pass_after_a_column_migration(
    engine: AsyncEngine,
    session: AsyncSession,
    keys: KeyService,
    scratch: Scratch,
) -> None:
    """pfctl rekey re-encrypts a column whose AAD location changed."""
    row_id = scratch.conversation_id
    dek_id = keys.active_global()
    blob = await keys.seal(
        dek_id=dek_id,
        table="conversations",
        column="title_enc_old",
        row_id=row_id,
        plaintext=b"title after migration",
    )
    await session.execute(
        text("UPDATE conversations SET title_enc = :b WHERE id = :c"),
        {"b": blob, "c": row_id},
    )
    await session.commit()
    with pytest.raises(DecryptionError):
        keys.open(table="conversations", column="title_enc", row_id=row_id, blob=blob)
    report = await rekey(
        engine,
        keys,
        RekeyRequest(
            table="conversations",
            column="title_enc",
            from_table="conversations",
            from_column="title_enc_old",
        ),
    )
    assert report.changed == 1
    rewritten = bytes(
        (
            await session.execute(
                text("SELECT title_enc FROM conversations WHERE id = :c"), {"c": row_id}
            )
        ).scalar_one()
    )
    assert rewritten != blob  # the value was re-encrypted, not just moved
    plaintext = keys.open(table="conversations", column="title_enc", row_id=row_id, blob=rewritten)
    assert plaintext == b"title after migration"


async def test_rotate_dek_reencrypts_global_rows(
    session: AsyncSession,
    engine: AsyncEngine,
    keys: KeyService,
    scratch: Scratch,
    cleanup: Cleanup,
) -> None:
    """pfctl keys rotate-dek moves retired-generation rows to the new DEK."""
    memory_id = new_id()
    dek_id = keys.active_global()
    sealed = await EncryptedText.seal(
        keys,
        ColumnRef(table="memory_items", column="content_enc", row_id=memory_id, dek_id=dek_id),
        "remembered fact",
    )
    await session.execute(
        text("INSERT INTO memory_items (id, user_id, content_enc) VALUES (:i, :u, :c)"),
        {"i": memory_id, "u": scratch.user_id, "c": sealed.blob},
    )
    await session.commit()
    cleanup("DELETE FROM memory_items WHERE id = :m", {"m": memory_id})
    old_dek = dek_id
    new_dek = await keys.rotate_global()
    assert new_dek is not None
    assert new_dek != old_dek
    # reads of the old generation still work before the pass (all versions)
    report = await reencrypt(engine, keys)
    assert report.per_column["memory_items.content_enc"] == 1
    raw = bytes(
        (
            await session.execute(
                text("SELECT content_enc FROM memory_items WHERE id = :m"), {"m": memory_id}
            )
        ).scalar_one()
    )
    header_dek = int.from_bytes(raw[3:7], "big")
    assert header_dek == new_dek
    assert keys.open(table="memory_items", column="content_enc", row_id=memory_id, blob=raw)
