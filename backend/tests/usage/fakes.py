"""In-memory twins of SqlBudgetStore and SqlProfileStore (the SQL side: tests/chat)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from app.services.audit import AuditEvent
from app.services.providers.registry import ModelProfile
from app.services.usage.budget import Amounts, PeriodTotal, ProfileTotal, UsageRow
from app.services.usage.periods import Period, period_start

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


def _sums(rows: Sequence[UsageRow]) -> tuple[int, int, int, Decimal]:
    return (
        len(rows),
        sum(row.tokens_in for row in rows),
        sum(row.tokens_out for row in rows),
        sum((row.cost_usd for row in rows), Decimal(0)),
    )


class MemoryBudgetStore:
    """Store and transaction in one object; a lock makes transactions serial."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, datetime], Amounts] = {}
        self.open: dict[str, datetime] = {}
        self.reset_at: datetime | None = None
        self.quota_usd: Decimal | None = None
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

    async def quota(self) -> Decimal | None:
        return self.quota_usd

    async def set_quota(self, monthly_usd: Decimal | None) -> None:
        self.quota_usd = monthly_usd

    async def spent_since(self, start: datetime) -> Decimal:
        return sum((row.cost_usd for row in self.ledger if row.ts > start), Decimal(0))

    async def insert_usage(self, row: UsageRow) -> None:
        self.ledger.append(row)

    async def totals_since(self, user_id: uuid.UUID, start: datetime) -> list[ProfileTotal]:
        rows = [row for row in self.ledger if row.user_id == user_id and row.ts >= start]
        return [
            ProfileTotal(profile, *_sums([row for row in rows if row.model_profile_id == profile]))
            for profile in dict.fromkeys(row.model_profile_id for row in rows)
        ]

    async def totals_by_period(
        self, user_id: uuid.UUID, start: datetime, period: Period
    ) -> list[PeriodTotal]:
        groups: dict[tuple[datetime, uuid.UUID], list[UsageRow]] = {}
        for row in self.ledger:
            if row.user_id == user_id and row.ts >= start:
                key = period_start(row.ts, period), row.model_profile_id
                groups.setdefault(key, []).append(row)
        return [
            PeriodTotal(profile, *_sums(rows), begin)
            for (begin, profile), rows in sorted(groups.items())
        ]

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
