"""User settings on PostgreSQL (C2 user_settings)."""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock, SystemClock
from app.core.crypto.columns import Sealed
from app.db.auditlog import append_events
from app.db.models import metadata
from app.services.audit import AuditEvent

_SETTINGS: Final = metadata.tables["user_settings"]


class SqlSettingsStore:
    def __init__(self, engine: AsyncEngine, clock: Clock | None = None) -> None:
        self._engine = engine
        self._clock = clock or SystemClock()

    async def user_settings(self, user_id: uuid.UUID) -> Sealed | None:
        query = select(_SETTINGS.c.settings_enc).where(_SETTINGS.c.user_id == user_id)
        async with self._engine.connect() as conn:
            return (await conn.execute(query)).scalar_one_or_none()

    async def save_settings(self, user_id: uuid.UUID, sealed: Sealed, event: AuditEvent) -> None:
        statement = insert(_SETTINGS).values(user_id=user_id, settings_enc=sealed)
        statement = statement.on_conflict_do_update(
            index_elements=[_SETTINGS.c.user_id],
            set_={"settings_enc": statement.excluded.settings_enc},
        )
        async with self._engine.begin() as conn:
            await conn.execute(statement)
            await append_events(conn, self._clock, [event])
