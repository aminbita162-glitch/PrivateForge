"""SettingsStore on PostgreSQL (C2 user_settings)."""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.crypto.columns import Sealed
from app.db.models import metadata

_SETTINGS: Final = metadata.tables["user_settings"]


class SqlSettingsStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def user_settings(self, user_id: uuid.UUID) -> Sealed | None:
        query = select(_SETTINGS.c.settings_enc).where(_SETTINGS.c.user_id == user_id)
        async with self._engine.connect() as conn:
            return (await conn.execute(query)).scalar_one_or_none()
