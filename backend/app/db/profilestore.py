"""ProfileStore on model_profiles (C2)."""

from __future__ import annotations

import uuid
from typing import Any, Final

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock
from app.db.auditlog import append_events
from app.db.models import metadata
from app.services.audit import AuditEvent
from app.services.providers.registry import ModelProfile

_PROFILES: Final = metadata.tables["model_profiles"]
_FIELDS: Final = tuple(ModelProfile.__dataclass_fields__)
_QUERY: Final = select(*(_PROFILES.c[name] for name in _FIELDS))


class SqlProfileStore:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    async def list(self) -> list[ModelProfile]:
        query = _QUERY.order_by(_PROFILES.c.sort_order.nulls_last(), _PROFILES.c.id)
        async with self._engine.connect() as conn:
            return [ModelProfile(**row) for row in (await conn.execute(query)).mappings()]

    async def get(self, profile_id: uuid.UUID) -> ModelProfile | None:
        async with self._engine.connect() as conn:
            result = await conn.execute(_QUERY.where(_PROFILES.c.id == profile_id))
            row = result.mappings().first()
        return None if row is None else ModelProfile(**row)

    async def save(self, profile: ModelProfile, event: AuditEvent) -> None:
        values: dict[str, Any] = {name: getattr(profile, name) for name in _FIELDS if name != "id"}
        values["params"] = dict(profile.params)
        async with self._engine.begin() as conn:
            await conn.execute(update(_PROFILES).where(_PROFILES.c.id == profile.id).values(values))
            await append_events(conn, self._clock, [event])
