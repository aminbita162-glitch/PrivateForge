"""In-memory twins of SqlBudgetStore and SqlProfileStore (the SQL side: tests/chat)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from app.services.audit import AuditEvent
from app.services.providers.registry import ModelProfile
from app.services.usage.budget import Amounts, ProfileTotal, UsageRow

FAST = ModelProfile(
    id=uuid.UUID(int=1),
    display_name="Fast",
    provider="openai",
    api_flavor="responses",
    model_id="synthetic-model",
    params={"max_output_tokens": 1000},
    context_window=10_000,
    price_in=Decimal("0.00001"),
    price_out=Decimal("0.0001"),
    is_enabled=True,
)
LOCAL = ModelProfile(
    id=uuid.UUID(int=2),
    display_name="Local",
    provider="local",
    model_id="synthetic-local",
    params={"max_output_tokens": 1000},
    context_window=10_000,
    is_enabled=True,
)


class MemoryBudgetStore:
    """Store and transaction in one object; a lock makes transactions serial."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, datetime], Amounts] = {}
        self.open: dict[str, datetime] = {}
        self.reset_at: datetime | None = None
        self.ledger: list[UsageRow] = []
        self.events: list[AuditEvent] = []
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[MemoryBudgetStore]:
        async with self._lock:
            yield self

    async def lock_windows(self, windows: Mapping[str, datetime]) -> dict[str, Amounts]:
        return {n: self.rows.setdefault((n, s), Amounts()) for n, s in sorted(windows.items())}

    async def add(self, window: str, start: datetime, change: Amounts) -> None:
        old = self.rows[window, start]
        reserved = max(old.reserved + change.reserved, Decimal(0))
        self.rows[window, start] = Amounts(old.spent + change.spent, reserved)

    async def trips(self) -> list[str]:
        return sorted(self.open)

    async def trip(self, reason: str, now: datetime) -> bool:
        if reason in self.open:
            return False
        self.open[reason] = now
        return True

    async def clear_trips(self, now: datetime) -> None:
        self.open.clear()
        self.reset_at = now

    async def last_reset(self) -> datetime | None:
        return self.reset_at

    async def spent_since(self, start: datetime) -> Decimal:
        return sum((row.cost_usd for row in self.ledger if row.ts > start), Decimal(0))

    async def insert_usage(self, row: UsageRow) -> None:
        self.ledger.append(row)

    async def totals_since(self, user_id: uuid.UUID, start: datetime) -> list[ProfileTotal]:
        totals: dict[uuid.UUID, ProfileTotal] = {}
        for row in self.ledger:
            if row.user_id == user_id and row.ts >= start:
                key = row.model_profile_id
                old = totals.get(key, ProfileTotal(key, 0, 0, 0, Decimal(0)))
                totals[key] = ProfileTotal(
                    key,
                    old.requests + 1,
                    old.tokens_in + row.tokens_in,
                    old.tokens_out + row.tokens_out,
                    old.cost_usd + row.cost_usd,
                )
        return list(totals.values())

    async def clear_reserved(self) -> None:
        self.rows = {key: Amounts(row.spent) for key, row in self.rows.items()}

    def audit(self, event: AuditEvent) -> None:
        self.events.append(event)

    @property
    def reserved(self) -> set[Decimal]:
        return {row.reserved for row in self.rows.values()}


class MemoryProfileStore:
    def __init__(self, *profiles: ModelProfile) -> None:
        self.rows = {profile.id: profile for profile in profiles or (FAST, LOCAL)}
        self.events: list[AuditEvent] = []

    async def list(self) -> list[ModelProfile]:
        return [*self.rows.values()]

    async def get(self, profile_id: uuid.UUID) -> ModelProfile | None:
        return self.rows.get(profile_id)

    async def save(self, profile: ModelProfile, event: AuditEvent) -> None:
        self.rows[profile.id] = profile
        self.events.append(event)

    def change(self, profile: ModelProfile, **changes: object) -> None:
        values = {name: getattr(profile, name) for name in profile.__dataclass_fields__}
        self.rows[profile.id] = replace(profile, **{**values, **changes})
