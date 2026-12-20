"""model_profiles seeds and the enable CHECK constraint (Phase 4 D5)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation
from app.db.tx import transaction
from app.db.uuid7 import new_id
from conftest import UserRow


async def _profile_id(session: AsyncSession, display_name: str) -> uuid.UUID:
    result = await session.execute(
        text("SELECT id FROM model_profiles WHERE display_name = :name"),
        {"name": display_name},
    )
    return uuid.UUID(str(result.scalar_one()))


async def test_seeded_profiles_are_present_and_disabled(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """Migration 0003 seeds exactly the four B7 profiles, all disabled."""
    rows = (
        await app_session.execute(
            text(
                "SELECT display_name, provider, model_id, is_enabled, price_in, price_out"
                " FROM model_profiles ORDER BY display_name"
            )
        )
    ).all()
    assert [(str(r[0]), str(r[1]), str(r[2]), bool(r[3]), r[4], r[5]) for r in rows] == [
        ("Fast", "openai", "UNSET", False, None, None),
        ("Local", "local", "UNSET", False, None, None),
        ("Reasoning", "openai", "UNSET", False, None, None),
        ("Standard", "openai", "UNSET", False, None, None),
    ]


async def test_enable_with_unset_model_rejected(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """CHECK: is_enabled stays false while model_id is 'UNSET'."""
    profile_id = await _profile_id(app_session, "Fast")
    with pytest.raises(IntegrityError):
        async with app_session.begin():
            await app_session.execute(
                text("UPDATE model_profiles SET is_enabled = true WHERE id = :id"),
                {"id": profile_id},
            )


async def test_openai_enable_without_prices_rejected(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """CHECK: an openai profile needs model_id, context window AND prices."""
    profile_id = await _profile_id(app_session, "Standard")
    with pytest.raises(IntegrityError):
        async with app_session.begin():
            await app_session.execute(
                text(
                    "UPDATE model_profiles SET is_enabled = true, model_id = 'm',"
                    " context_window = 100 WHERE id = :id"
                ),
                {"id": profile_id},
            )


async def test_local_enable_without_prices_allowed_then_rolled_back(
    app_session: AsyncSession, make_user: UserRow
) -> None:
    """CHECK: local profiles may be enabled without prices (C2); not persisted."""
    profile_id = await _profile_id(app_session, "Local")
    await app_session.execute(
        text(
            "UPDATE model_profiles SET is_enabled = true, model_id = 'm',"
            " context_window = 100 WHERE id = :id"
        ),
        {"id": profile_id},
    )
    enabled = (
        await app_session.execute(
            text("SELECT is_enabled FROM model_profiles WHERE id = :id"),
            {"id": profile_id},
        )
    ).scalar_one()
    assert enabled is True
    await app_session.rollback()
    enabled_after = (
        await app_session.execute(
            text("SELECT is_enabled FROM model_profiles WHERE id = :id"),
            {"id": profile_id},
        )
    ).scalar_one()
    assert enabled_after is False


async def test_files_scope_check_enforced(app_session: AsyncSession, make_user: UserRow) -> None:
    """files CHECK: (key_scope = 'conversation') = (conversation_id IS NOT NULL)."""
    conversation_id = new_id()
    async with transaction(app_session):
        app_session.add(
            Conversation(id=conversation_id, user_id=make_user.id, sensitivity="SENSITIVE")
        )
    # user_global with a conversation => rejected
    with pytest.raises(IntegrityError):
        async with app_session.begin():
            await app_session.execute(
                text(
                    "INSERT INTO files (id, user_id, key_scope, conversation_id,"
                    " object_key, sha256, mime, size)"
                    " VALUES (:id, :user_id, 'user_global', :conversation_id,"
                    " :object_key, :sha256, 'application/octet-stream', 1)"
                ),
                {
                    "id": new_id(),
                    "user_id": make_user.id,
                    "conversation_id": conversation_id,
                    "object_key": f"q/{new_id().hex}.bin",
                    "sha256": b"\x01" * 32,
                },
            )
    # conversation scope without a conversation => rejected
    with pytest.raises(IntegrityError):
        async with app_session.begin():
            await app_session.execute(
                text(
                    "INSERT INTO files (id, user_id, key_scope, object_key, sha256,"
                    " mime, size)"
                    " VALUES (:id, :user_id, 'conversation', :object_key, :sha256,"
                    " 'application/octet-stream', 1)"
                ),
                {
                    "id": new_id(),
                    "user_id": make_user.id,
                    "object_key": f"q/{new_id().hex}.bin",
                    "sha256": b"\x02" * 32,
                },
            )
