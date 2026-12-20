"""Grants: pf_app is insert-only on the audit tables (C2, migration 0006)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.uuid7 import new_id
from conftest import Cleanup, UserRow


async def test_pf_app_can_insert_but_not_update_or_delete_audit_log(
    app_session: AsyncSession, cleanup: Cleanup, make_user: UserRow
) -> None:
    marker = f"marker-{new_id().hex}"
    row_hash = b"\x03" * 32
    async with app_session.begin():
        await app_session.execute(
            text("INSERT INTO audit_log (ts, action, row_hash) VALUES (now(), :m, :h)"),
            {"m": marker, "h": row_hash},
        )
    cleanup("DELETE FROM audit_log WHERE action = :m", {"m": marker})
    with pytest.raises(ProgrammingError):
        async with app_session.begin():
            await app_session.execute(
                text("UPDATE audit_log SET ts = now() WHERE action = :m"), {"m": marker}
            )
    with pytest.raises(ProgrammingError):
        async with app_session.begin():
            await app_session.execute(
                text("DELETE FROM audit_log WHERE action = :m"), {"m": marker}
            )


async def test_pf_app_can_insert_but_not_update_or_delete_egress_audit(
    app_session: AsyncSession, cleanup: Cleanup, make_user: UserRow
) -> None:
    marker = f"marker-{new_id().hex}"
    async with app_session.begin():
        await app_session.execute(
            text("INSERT INTO egress_audit (ts, provider) VALUES (now(), :m)"),
            {"m": marker},
        )
    cleanup("DELETE FROM egress_audit WHERE provider = :m", {"m": marker})
    with pytest.raises(ProgrammingError):
        async with app_session.begin():
            await app_session.execute(
                text("UPDATE egress_audit SET ts = now() WHERE provider = :m"),
                {"m": marker},
            )
    with pytest.raises(ProgrammingError):
        async with app_session.begin():
            await app_session.execute(
                text("DELETE FROM egress_audit WHERE provider = :m"), {"m": marker}
            )


async def test_pf_app_can_insert_but_not_update_or_delete_checkpoints(
    app_session: AsyncSession, cleanup: Cleanup, make_user: UserRow
) -> None:
    chain_hash = b"\x03" * 32
    async with app_session.begin():
        await app_session.execute(
            text(
                "INSERT INTO audit_checkpoints (ts, chain, last_deleted_id, chain_hash)"
                " VALUES (now(), 'audit_log', 0, :h)"
            ),
            {"h": chain_hash},
        )
    cleanup("DELETE FROM audit_checkpoints WHERE chain_hash = :h", {"h": chain_hash})
    with pytest.raises(ProgrammingError):
        async with app_session.begin():
            await app_session.execute(
                text("UPDATE audit_checkpoints SET ts = now() WHERE chain_hash = :h"),
                {"h": chain_hash},
            )
    with pytest.raises(ProgrammingError):
        async with app_session.begin():
            await app_session.execute(
                text("DELETE FROM audit_checkpoints WHERE chain_hash = :h"),
                {"h": chain_hash},
            )


async def test_pf_app_cannot_create_tables(app_session: AsyncSession, make_user: UserRow) -> None:
    """pf_app has no DDL rights (NOCREATEDB/NOCREATEROLE, no CREATE on schema)."""
    with pytest.raises(ProgrammingError):
        async with app_session.begin():
            await app_session.execute(text("CREATE TABLE pf_should_not_exist (id int)"))
