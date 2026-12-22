"""Schema integrity tests (Phase 4 D5): branch uniqueness, columns, CHECKs."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db.models import Conversation, Message
from app.db.tx import transaction
from app.db.uuid7 import new_id
from conftest import Cleanup, UserRow, sealed_content

MESSAGES_COLUMNS = {
    "id",
    "conversation_id",
    "parent_id",
    "branch_index",
    "role",
    "content_enc",
    "key_version",
    "status",
    "error_code",
    "model_profile_id",
    "tokens_in",
    "tokens_out",
    "cost_usd",
    "created_at",
    "completed_at",
}


async def _make_conversation(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID:
    conversation_id = new_id()
    async with transaction(session):
        session.add(Conversation(id=conversation_id, user_id=user_id, sensitivity="SENSITIVE"))
    return conversation_id


async def _add_message(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    *,
    parent_id: uuid.UUID | None,
    branch_index: int,
) -> uuid.UUID:
    message_id = new_id()
    async with transaction(session):
        session.add(
            Message(
                id=message_id,
                conversation_id=conversation_id,
                parent_id=parent_id,
                branch_index=branch_index,
                role="user",
                content_enc=sealed_content(message_id),
                key_version=1,
                status="CREATED",
            )
        )
    return message_id


async def test_two_roots_in_one_conversation_rejected(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """uq_messages_root_branch: one root message per branch index per conversation."""
    conversation_id = await _make_conversation(app_session, make_user.id)
    await _add_message(app_session, conversation_id, parent_id=None, branch_index=0)
    with pytest.raises(IntegrityError):
        await _add_message(app_session, conversation_id, parent_id=None, branch_index=0)


async def test_sibling_branches_unique(app_session: AsyncSession, make_user: UserRow) -> None:
    """UNIQUE (parent_id, branch_index) is enforced for non-root messages."""
    conversation_id = await _make_conversation(app_session, make_user.id)
    root_id = await _add_message(app_session, conversation_id, parent_id=None, branch_index=0)
    await _add_message(app_session, conversation_id, parent_id=root_id, branch_index=1)
    with pytest.raises(IntegrityError):
        await _add_message(app_session, conversation_id, parent_id=root_id, branch_index=1)


async def test_messages_has_no_idempotency_key_column(app_engine: AsyncEngine) -> None:
    """The messages table matches C2 exactly (no idempotency_key column)."""
    async with app_engine.connect() as conn:
        columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"] for column in inspect(sync_conn).get_columns("messages")
            }
        )
    assert columns == MESSAGES_COLUMNS


async def test_role_and_status_check_constraints(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """role/status CHECKs reject values outside the C2 lists."""
    conversation_id = await _make_conversation(app_session, make_user.id)
    guest_id = new_id()
    with pytest.raises(IntegrityError):
        async with transaction(app_session):
            app_session.add(
                Message(
                    id=guest_id,
                    conversation_id=conversation_id,
                    branch_index=0,
                    role="guest",  # not in ('user','assistant','system','tool')
                    content_enc=sealed_content(guest_id),
                    key_version=1,
                    status="CREATED",
                )
            )


async def test_purge_queue_trigger_fires_on_file_delete(
    app_engine: AsyncEngine,
    app_session: AsyncSession,
    make_user: UserRow,
    cleanup: Cleanup,
) -> None:
    """files AFTER DELETE trigger inserts the object_key into object_purge_queue."""
    conversation_id = await _make_conversation(app_session, make_user.id)
    object_key = f"c/{new_id().hex}.bin"
    async with app_session.begin():
        await app_session.execute(
            text(
                "INSERT INTO files (id, user_id, key_scope, conversation_id, object_key,"
                " sha256, mime, size)"
                " VALUES (:id, :user_id, 'conversation', :conversation_id, :object_key,"
                " :sha256, 'application/octet-stream', 1)"
            ),
            {
                "id": new_id(),
                "user_id": make_user.id,
                "conversation_id": conversation_id,
                "object_key": object_key,
                "sha256": b"\x01" * 32,
            },
        )
    cleanup(
        "DELETE FROM object_purge_queue WHERE object_key = :object_key",
        {"object_key": object_key},
    )
    async with app_session.begin():
        await app_session.execute(
            text("DELETE FROM files WHERE object_key = :object_key"),
            {"object_key": object_key},
        )
    async with app_engine.connect() as conn:
        queued = (
            await conn.execute(
                text("SELECT count(*) FROM object_purge_queue WHERE object_key = :k"),
                {"k": object_key},
            )
        ).scalar_one()
    assert queued == 1
