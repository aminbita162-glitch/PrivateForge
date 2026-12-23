"""ApprovalStore on image_approvals (C2, D3b): every change is a compare-and-set."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from sqlalchemy import RowMapping, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import metadata
from app.services.privacy.approvals import Approval, ApprovalState, Binding

_APPROVALS: Final = metadata.tables["image_approvals"]


def _approval(row: RowMapping) -> Approval:
    return Approval(
        id=row["id"],
        binding=Binding(row["message_id"], row["file_id"], bytes(row["sanitized_sha256"])),
        state=ApprovalState(row["state"]),
        expires_at=row["expires_at"],
        decided_at=row["decided_at"],
    )


class SqlApprovalStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def insert(self, approval: Approval) -> None:
        values = {
            "id": approval.id,
            "message_id": approval.binding.message_id,
            "file_id": approval.binding.file_id,
            "sanitized_sha256": approval.binding.sha256,
            "state": approval.state.value,
            "expires_at": approval.expires_at,
        }
        async with self._engine.begin() as conn:
            await conn.execute(insert(_APPROVALS).values(values))

    async def get(self, approval_id: uuid.UUID) -> Approval | None:
        query = select(_APPROVALS).where(_APPROVALS.c.id == approval_id)
        async with self._engine.connect() as conn:
            row = (await conn.execute(query)).mappings().first()
        return None if row is None else _approval(row)

    async def of_message(self, message_id: uuid.UUID) -> list[Approval]:
        # The ids are UUIDv7, so their order is the order of creation.
        query = (
            select(_APPROVALS)
            .where(_APPROVALS.c.message_id == message_id)
            .order_by(_APPROVALS.c.id)
        )
        async with self._engine.connect() as conn:
            return [_approval(row) for row in (await conn.execute(query)).mappings()]

    async def decide(self, approval_id: uuid.UUID, state: ApprovalState, now: datetime) -> bool:
        query = (
            update(_APPROVALS)
            .where(
                _APPROVALS.c.id == approval_id,
                _APPROVALS.c.state == ApprovalState.PENDING.value,
                _APPROVALS.c.expires_at > now,
            )
            .values(state=state.value, decided_at=now)
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def consume(self, bindings: Sequence[Binding], now: datetime) -> bool:
        async with self._engine.connect() as conn:
            for binding in bindings:
                usable = (
                    select(_APPROVALS.c.id)
                    .where(
                        _APPROVALS.c.message_id == binding.message_id,
                        _APPROVALS.c.file_id == binding.file_id,
                        _APPROVALS.c.sanitized_sha256 == binding.sha256,
                        _APPROVALS.c.state == ApprovalState.APPROVED.value,
                        _APPROVALS.c.expires_at > now,
                    )
                    .limit(1)
                    .with_for_update()
                    .scalar_subquery()
                )
                query = (
                    update(_APPROVALS)
                    .where(_APPROVALS.c.id == usable)
                    .values(state=ApprovalState.CONSUMED.value)
                )
                if (await conn.execute(query)).rowcount != 1:
                    await conn.rollback()
                    return False
            await conn.commit()
        return True
