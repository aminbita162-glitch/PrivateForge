"""fk_active_leaf is DEFERRABLE INITIALLY DEFERRED (C2, migration 0003)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.uuid7 import new_id
from conftest import UserRow


async def test_active_leaf_can_reference_a_message_inserted_later(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """One transaction may insert the conversation (leaf set) before the message."""
    conversation_id = new_id()
    message_id = new_id()
    async with app_session.begin():
        await app_session.execute(
            text(
                "INSERT INTO conversations (id, user_id, sensitivity, active_leaf_id)"
                " VALUES (:conversation_id, :user_id, 'SENSITIVE', :message_id)"
            ),
            {"conversation_id": conversation_id, "user_id": make_user.id, "message_id": message_id},
        )
        await app_session.execute(
            text(
                "INSERT INTO messages (id, conversation_id, branch_index, role,"
                " content_enc, key_version, status)"
                " VALUES (:message_id, :conversation_id, 0, 'user', :content, 1, 'CREATED')"
            ),
            {
                "message_id": message_id,
                "conversation_id": conversation_id,
                "content": b"synthetic",
            },
        )
    async with app_session.begin():
        leaf = (
            await app_session.execute(
                text("SELECT active_leaf_id FROM conversations WHERE id = :id"),
                {"id": conversation_id},
            )
        ).scalar_one()
        assert leaf == message_id


async def test_active_leaf_must_resolve_at_commit(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """A dangling active_leaf_id is only rejected at COMMIT (deferred check)."""
    conversation_id = new_id()
    with pytest.raises(IntegrityError):
        async with app_session.begin():
            await app_session.execute(
                text(
                    "INSERT INTO conversations (id, user_id, sensitivity, active_leaf_id)"
                    " VALUES (:conversation_id, :user_id, 'SENSITIVE', :missing)"
                ),
                {
                    "conversation_id": conversation_id,
                    "user_id": make_user.id,
                    "missing": new_id(),
                },
            )


async def test_uuid7_ids(app_session: AsyncSession, make_user: UserRow) -> None:
    """Sanity: application-generated ids are version 7 (B7)."""
    conversation_id = new_id()
    async with app_session.begin():
        await app_session.execute(
            text(
                "INSERT INTO conversations (id, user_id, sensitivity)"
                " VALUES (:id, :user_id, 'SENSITIVE')"
            ),
            {"id": conversation_id, "user_id": make_user.id},
        )
    assert conversation_id.version == 7
    assert isinstance(conversation_id, uuid.UUID)
