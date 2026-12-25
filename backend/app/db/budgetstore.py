"""BudgetStore on budget_state and usage_ledger (C2, ADR-022).

The breaker keeps its state in budget_state too, so that pfctl (another process) sees and
resets it: a row "trip:<reason>" per open reason and one row "reset" with the last reset. The
quota is a row "quota" whose amount is the monthly budget.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Clock
from app.db.auditlog import append_events
from app.db.models import metadata
from app.services.audit import AuditEvent
from app.services.usage.budget import Amounts, PeriodTotal, ProfileTotal, UsageRow
from app.services.usage.periods import Period

_STATE: Final = metadata.tables["budget_state"]
_LEDGER: Final = metadata.tables["usage_ledger"]
_TRIP: Final = "trip:"
_RESET: Final = "reset"
_QUOTA: Final = "quota"
_ALWAYS: Final = datetime(1970, 1, 1, tzinfo=UTC)


class SqlBudgetTx:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn
        self.events: list[AuditEvent] = []

    async def lock_windows(self, windows: Mapping[str, datetime]) -> dict[str, Amounts]:
        held: dict[str, Amounts] = {}
        for name, start in sorted(windows.items()):
            values = {"window": name, "window_start": start}
            await self._conn.execute(pg_insert(_STATE).values(values).on_conflict_do_nothing())
            row = (
                await self._conn.execute(
                    select(_STATE.c.spent_usd, _STATE.c.reserved_usd)
                    .where(_STATE.c.window == name, _STATE.c.window_start == start)
                    .with_for_update()
                )
            ).one()
            held[name] = Amounts(Decimal(row[0]), Decimal(row[1]))
        return held

    async def add(self, window: str, start: datetime, change: Amounts) -> None:
        await self._conn.execute(
            update(_STATE)
            .where(_STATE.c.window == window, _STATE.c.window_start == start)
            .values(
                spent_usd=_STATE.c.spent_usd + change.spent,
                reserved_usd=func.greatest(_STATE.c.reserved_usd + change.reserved, 0),
            )
        )

    async def trips(self) -> list[str]:
        result = await self._conn.execute(
            select(_STATE.c.window)
            .where(_STATE.c.window.startswith(_TRIP, autoescape=True))
            .order_by(_STATE.c.window)
        )
        return [str(name).removeprefix(_TRIP) for name in result.scalars()]

    async def trip(self, reason: str, now: datetime) -> bool:
        if reason in await self.trips():
            return False
        await self._conn.execute(insert(_STATE).values(window=_TRIP + reason, window_start=now))
        return True

    async def clear_trips(self, now: datetime) -> None:
        await self._conn.execute(
            delete(_STATE).where(
                _STATE.c.window.startswith(_TRIP, autoescape=True) | (_STATE.c.window == _RESET)
            )
        )
        await self._conn.execute(insert(_STATE).values(window=_RESET, window_start=now))

    async def last_reset(self) -> datetime | None:
        result = await self._conn.execute(
            select(func.max(_STATE.c.window_start)).where(_STATE.c.window == _RESET)
        )
        value: datetime | None = result.scalar()
        return value

    async def quota(self) -> Decimal | None:
        value = await self._conn.execute(
            select(_STATE.c.spent_usd).where(_STATE.c.window == _QUOTA)
        )
        found = value.scalar_one_or_none()
        return None if found is None else Decimal(found)

    async def set_quota(self, monthly_usd: Decimal | None) -> None:
        await self._conn.execute(delete(_STATE).where(_STATE.c.window == _QUOTA))
        if monthly_usd is not None:
            values = {"window": _QUOTA, "window_start": _ALWAYS, "spent_usd": monthly_usd}
            await self._conn.execute(insert(_STATE).values(values))

    async def spent_since(self, start: datetime) -> Decimal:
        result = await self._conn.execute(
            select(func.coalesce(func.sum(_LEDGER.c.cost_usd), 0)).where(_LEDGER.c.ts > start)
        )
        return Decimal(result.scalar_one())

    async def insert_usage(self, row: UsageRow) -> None:
        values = {name: getattr(row, name) for name in row.__dataclass_fields__}
        await self._conn.execute(insert(_LEDGER).values(values))

    async def totals_since(self, user_id: uuid.UUID, start: datetime) -> list[ProfileTotal]:
        profile = _LEDGER.c.model_profile_id
        result = await self._conn.execute(
            select(
                profile,
                func.count(),
                func.sum(_LEDGER.c.tokens_in),
                func.sum(_LEDGER.c.tokens_out),
                func.sum(_LEDGER.c.cost_usd),
            )
            .where(_LEDGER.c.user_id == user_id, _LEDGER.c.ts >= start)
            .group_by(profile)
            .order_by(profile)
        )
        return [ProfileTotal(r[0], int(r[1]), int(r[2]), int(r[3]), Decimal(r[4])) for r in result]

    async def totals_by_period(
        self, user_id: uuid.UUID, start: datetime, period: Period
    ) -> list[PeriodTotal]:
        begin = func.date_trunc(period, _LEDGER.c.ts, "UTC").label("begin")
        profile = _LEDGER.c.model_profile_id
        result = await self._conn.execute(
            select(
                begin,
                profile,
                func.count(),
                func.sum(_LEDGER.c.tokens_in),
                func.sum(_LEDGER.c.tokens_out),
                func.sum(_LEDGER.c.cost_usd),
            )
            .where(_LEDGER.c.user_id == user_id, _LEDGER.c.ts >= start)
            .group_by(text("1, 2"))
            .order_by(text("1, 2"))
        )
        return [
            PeriodTotal(
                start=row[0],
                model_profile_id=row[1],
                requests=int(row[2]),
                tokens_in=int(row[3]),
                tokens_out=int(row[4]),
                cost_usd=Decimal(row[5]),
            )
            for row in result
        ]

    async def clear_reserved(self) -> None:
        await self._conn.execute(
            update(_STATE).where(_STATE.c.reserved_usd != 0).values(reserved_usd=0)
        )

    def audit(self, event: AuditEvent) -> None:
        self.events.append(event)


class SqlBudgetStore:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[SqlBudgetTx]:
        async with self._engine.begin() as conn:
            tx = SqlBudgetTx(conn)
            yield tx
            await append_events(conn, self._clock, tx.events)
