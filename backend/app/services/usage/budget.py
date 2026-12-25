"""Budget circuit breaker (ADR-022, C6).

Caps: hourly 10 %, daily 20 % and monthly 100 % of PF_MONTHLY_BUDGET_USD. A request reserves
its worst case in every window before anything is sent and settles with the real cost. The
breaker trips on burn rate and on loops; it stays open, also across restarts, until the
owner resets it. Local profiles never come here.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Protocol

import structlog

from app.core.clock import Clock
from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent
from app.services.providers.registry import ModelProfile

#: Window name => percent of the monthly cap.
WINDOW_PERCENT: Final = {"daily": 20, "hourly": 10, "monthly": 100}
BURN_WINDOW: Final = timedelta(minutes=15)
BURN_PERCENT_OF_DAILY: Final = 40
LOOP_WINDOW: Final = timedelta(seconds=60)
LOOP_COUNT: Final = 3
TRIP_BURN_RATE: Final = "burn_rate"
TRIP_LOOP: Final = "loop"
#: Set by the honeytoken canary (C7.4) through open_circuit().
TRIP_HONEYTOKEN: Final = "honeytoken"

log = structlog.get_logger("app.budget")


@dataclass(frozen=True)
class Amounts:
    spent: Decimal = Decimal(0)
    reserved: Decimal = Decimal(0)


@dataclass(frozen=True)
class UsageRow:
    """One usage_ledger row."""

    user_id: uuid.UUID
    ts: datetime
    model_profile_id: uuid.UUID
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal


@dataclass(frozen=True)
class ProfileTotal:
    model_profile_id: uuid.UUID
    requests: int
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal


@dataclass(frozen=True)
class Reservation:
    """What one request holds in the windows that were current when it started."""

    amount: Decimal
    windows: Mapping[str, datetime]


@dataclass(frozen=True)
class WindowStatus:
    window: str
    start: datetime
    cap_usd: Decimal
    spent_usd: Decimal
    reserved_usd: Decimal

    @property
    def used(self) -> Decimal:
        """Spent and reserved part of the cap; without a budget everything spent is too much."""
        taken = self.spent_usd + self.reserved_usd
        return taken / self.cap_usd if self.cap_usd else Decimal(int(taken > 0))


@dataclass(frozen=True)
class BudgetStatus:
    windows: list[WindowStatus]
    #: Reasons of an open circuit; empty = closed.
    trips: list[str]


class BudgetTx(Protocol):
    """Statements inside one transaction."""

    async def lock_windows(self, windows: Mapping[str, datetime]) -> dict[str, Amounts]:
        """Create missing rows and lock all of them (in name order)."""
        ...

    async def add(self, window: str, start: datetime, change: Amounts) -> None: ...

    async def trips(self) -> list[str]: ...

    async def trip(self, reason: str, now: datetime) -> bool:
        """Open the circuit; False when it is already open for this reason."""
        ...

    async def clear_trips(self, now: datetime) -> None:
        """Close the circuit and remember when."""
        ...

    async def last_reset(self) -> datetime | None: ...

    async def spent_since(self, start: datetime) -> Decimal: ...

    async def insert_usage(self, row: UsageRow) -> None: ...

    async def totals_since(self, user_id: uuid.UUID, start: datetime) -> list[ProfileTotal]: ...

    async def clear_reserved(self) -> None: ...

    def audit(self, event: AuditEvent) -> None: ...


class BudgetStore(Protocol):
    def begin(self) -> AbstractAsyncContextManager[BudgetTx]: ...


def window_starts(now: datetime) -> dict[str, datetime]:
    """Start of the current hour, day and month (UTC)."""
    hour = now.replace(minute=0, second=0, microsecond=0)
    day = hour.replace(hour=0)
    return {"daily": day, "hourly": hour, "monthly": day.replace(day=1)}


@dataclass
class BudgetRequest:
    """One request before it is sent."""

    profile: ModelProfile
    tokens_in: int
    payload_sha256: bytes
    #: An explicit repeat by the user (regenerate) is not a loop.
    user_repeat: bool = False
    #: A re-authentication allows this one request to exceed the caps.
    override: bool = False


@dataclass
class BudgetService:
    store: BudgetStore
    clock: Clock
    monthly_usd: Decimal
    _recent: dict[bytes, deque[datetime]] = field(default_factory=dict)

    def cap(self, window: str) -> Decimal:
        return self.monthly_usd * WINDOW_PERCENT[window] / 100

    async def reserve(self, request: BudgetRequest) -> Reservation | None:
        """Hold the worst-case cost; None for local profiles.

        402 BUDGET_EXCEEDED when a cap would be exceeded, 503 BUDGET_CIRCUIT_OPEN when
        the breaker is open.
        """
        profile = request.profile
        if profile.provider == "local":
            return None
        now = self.clock.now()
        amount = profile.cost(request.tokens_in, profile.max_output_tokens)
        windows = window_starts(now)
        exceeded: str | None = None
        async with self.store.begin() as tx:
            held = await tx.lock_windows(windows)
            trips = await tx.trips()
            if not trips and self._is_loop(request, now, await tx.last_reset()):
                await self._trip(tx, TRIP_LOOP, now)
                trips = [TRIP_LOOP]
            if not trips and not request.override:
                exceeded = self._exceeded(held, amount)
            if not trips and exceeded is None:
                for name, start in windows.items():
                    await tx.add(name, start, Amounts(reserved=amount))
        if trips:
            raise ApiError(503, "BUDGET_CIRCUIT_OPEN", details={"reasons": trips})
        if exceeded is not None:
            log.warning("budget.exceeded", window=exceeded)
            raise ApiError(402, "BUDGET_EXCEEDED", details={"window": exceeded})
        return Reservation(amount, windows)

    async def settle(self, reservation: Reservation | None, usage: UsageRow | None) -> None:
        """Release the reservation, book the usage and check the burn rate."""
        spent = Decimal(0) if usage is None else usage.cost_usd
        async with self.store.begin() as tx:
            if reservation is not None:
                await tx.lock_windows(reservation.windows)
                for name, start in reservation.windows.items():
                    await tx.add(name, start, Amounts(spent, -reservation.amount))
            if usage is not None:
                await tx.insert_usage(usage)
            if spent > 0:
                await self._check_burn_rate(tx)

    async def status(self) -> BudgetStatus:
        windows = window_starts(self.clock.now())
        async with self.store.begin() as tx:
            held = await tx.lock_windows(windows)
            trips = await tx.trips()
        rows = [
            WindowStatus(name, start, self.cap(name), held[name].spent, held[name].reserved)
            for name, start in windows.items()
        ]
        return BudgetStatus(rows, trips)

    async def month_totals(self, user_id: uuid.UUID) -> list[ProfileTotal]:
        async with self.store.begin() as tx:
            return await tx.totals_since(user_id, window_starts(self.clock.now())["monthly"])

    async def reset(self, actor: uuid.UUID | None) -> list[str]:
        """Close the circuit; earlier spending and payloads no longer count for a trip."""
        async with self.store.begin() as tx:
            trips = await tx.trips()
            await tx.clear_trips(self.clock.now())
            tx.audit(AuditEvent(Action.BUDGET_RESET, actor=actor, target=",".join(trips) or None))
        log.warning("budget.reset", reasons=trips)
        return trips

    async def release_orphans(self) -> None:
        """At startup nothing is in flight (one process), so nothing may stay reserved."""
        async with self.store.begin() as tx:
            await tx.clear_reserved()

    def _exceeded(self, held: Mapping[str, Amounts], amount: Decimal) -> str | None:
        for name, current in held.items():
            if current.spent + current.reserved + amount > self.cap(name):
                return name
        return None

    def _is_loop(self, request: BudgetRequest, now: datetime, reset: datetime | None) -> bool:
        """Count this payload; True when it is the third identical one within 60 s."""
        self._forget_old(now, reset)
        if request.user_repeat:
            return False
        times = self._recent.setdefault(request.payload_sha256, deque())
        times.append(now)
        return len(times) >= LOOP_COUNT

    def _forget_old(self, now: datetime, reset: datetime | None) -> None:
        oldest = now - LOOP_WINDOW
        for key, times in list(self._recent.items()):
            while times and (times[0] <= oldest or (reset is not None and times[0] <= reset)):
                times.popleft()
            if not times:
                del self._recent[key]

    async def _check_burn_rate(self, tx: BudgetTx) -> None:
        now = self.clock.now()
        reset = await tx.last_reset()
        start = now - BURN_WINDOW if reset is None else max(now - BURN_WINDOW, reset)
        if await tx.spent_since(start) > self.cap("daily") * BURN_PERCENT_OF_DAILY / 100:
            await self._trip(tx, TRIP_BURN_RATE, now)

    async def open_circuit(self, reason: str) -> None:
        """Stop all external sends until the owner resets (honeytoken alarm, C7.4)."""
        async with self.store.begin() as tx:
            await self._trip(tx, reason, self.clock.now())

    async def _trip(self, tx: BudgetTx, reason: str, now: datetime) -> None:
        if await tx.trip(reason, now):
            tx.audit(AuditEvent(Action.BUDGET_TRIPPED, target=reason))
            log.critical("budget.tripped", reason=reason)


def describe(status: BudgetStatus) -> Sequence[str]:
    """Lines for pfctl budget status."""
    lines = [
        f"{row.window}: cap {row.cap_usd:.6f} spent {row.spent_usd:.6f}"
        f" reserved {row.reserved_usd:.6f} USD"
        for row in status.windows
    ]
    return [
        *lines,
        "circuit: " + (f"OPEN ({', '.join(status.trips)})" if status.trips else "closed"),
    ]
