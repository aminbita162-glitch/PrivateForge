"""Cascade behaviour: deleting a conversation crypto-shreds its data (C2)."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db.models import Conversation, ConversationKey, File, Message
from app.db.tx import transaction
from app.db.uuid7 import new_id
from conftest import Cleanup, UserRow, sealed_content


async def test_conversation_delete_cascades_and_nulls_egress_audit(
    app_session: AsyncSession,
    app_engine: AsyncEngine,
    cleanup: Cleanup,
    make_user: UserRow,
) -> None:
    """Deleting a conversation removes all dependent rows; egress_audit survives
    with conversation_id NULL (C2 purge semantics)."""
    user_id: uuid.UUID = make_user.id
    conversation_id = new_id()
    message_id = new_id()
    object_key = f"q/{new_id().hex}.bin"
    marker = f"marker-{new_id().hex}"

    async with transaction(app_session):
        app_session.add(Conversation(id=conversation_id, user_id=user_id, sensitivity="SENSITIVE"))
    async with transaction(app_session):
        app_session.add(
            Message(
                id=message_id,
                conversation_id=conversation_id,
                branch_index=0,
                role="user",
                content_enc=sealed_content(message_id),
                key_version=1,
                status="CREATED",
            )
        )
    async with transaction(app_session):
        app_session.add(
            ConversationKey(
                conversation_id=conversation_id,
                key_version=1,
                dek_wrapped=b"synthetic",
                kek_id=1,
            )
        )
        app_session.add(
            File(
                id=new_id(),
                user_id=user_id,
                key_scope="conversation",
                conversation_id=conversation_id,
                object_key=object_key,
                sha256=b"\x01" * 32,
                mime="application/octet-stream",
                size=1,
            )
        )
        reply_id = new_id()
        app_session.add(
            Message(
                id=reply_id,
                conversation_id=conversation_id,
                parent_id=message_id,
                branch_index=1,
                role="assistant",
                content_enc=sealed_content(reply_id),
                key_version=1,
                status="COMPLETED",
            )
        )
    async with transaction(app_session):
        await app_session.execute(
            text(
                "INSERT INTO message_chunks (message_id, seq, delta_enc)"
                " VALUES (:message_id, 0, :delta)"
            ),
            {"message_id": message_id, "delta": b"synthetic"},
        )
        await app_session.execute(
            text(
                "INSERT INTO pseudonym_map (conversation_id, placeholder, kind,"
                " original_enc) VALUES (:conversation_id, 'PERSON_1', 'PERSON', :enc)"
            ),
            {"conversation_id": conversation_id, "enc": b"synthetic"},
        )
        await app_session.execute(
            text(
                "INSERT INTO egress_audit (ts, conversation_id, provider)"
                " VALUES (now(), :conversation_id, :provider)"
            ),
            {"conversation_id": conversation_id, "provider": marker},
        )
    cleanup("DELETE FROM egress_audit WHERE provider = :m", {"m": marker})
    cleanup("DELETE FROM object_purge_queue WHERE object_key = :k", {"k": object_key})

    async with transaction(app_session):
        await app_session.execute(
            text("DELETE FROM conversations WHERE id = :id"),
            {"id": conversation_id},
        )

    async with app_engine.connect() as conn:
        counts = {
            str(row[0]): int(row[1])
            for row in await conn.execute(
                text(
                    "SELECT 'messages', count(*) FROM messages"
                    " WHERE conversation_id = :id"
                    " UNION ALL SELECT 'message_chunks', count(*)"
                    " FROM message_chunks WHERE message_id = :message_id"
                    " UNION ALL SELECT 'conversation_keys', count(*)"
                    " FROM conversation_keys WHERE conversation_id = :id"
                    " UNION ALL SELECT 'files', count(*) FROM files"
                    " WHERE conversation_id = :id"
                    " UNION ALL SELECT 'pseudonym_map', count(*)"
                    " FROM pseudonym_map WHERE conversation_id = :id"
                ),
                {"id": conversation_id, "message_id": message_id},
            )
        }
        audit_rows = (
            await conn.execute(
                text("SELECT conversation_id FROM egress_audit WHERE provider = :m"),
                {"m": marker},
            )
        ).all()
    assert counts == {
        "messages": 0,
        "message_chunks": 0,
        "conversation_keys": 0,
        "files": 0,
        "pseudonym_map": 0,
    }
    assert len(audit_rows) == 1
    assert audit_rows[0][0] is None
