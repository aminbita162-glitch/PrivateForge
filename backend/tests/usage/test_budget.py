"""Budget circuit breaker (ADR-022, C6, G39)."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.clock import FrozenClock
from app.core.errors import ApiError
from app.services.usage.budget import (
    BudgetRequest,
    BudgetService,
    Reservation,
    UsageRow,
    window_starts,
)
from tests.usage.fakes import FAST, LOCAL, MemoryBudgetStore

USER = uuid.UUID(int=9)


@pytest.fixture
def store() -> MemoryBudgetStore:
    return MemoryBudgetStore()


@pytest.fixture
def budget(store: MemoryBudgetStore, clock: FrozenClock) -> BudgetService:
    """Monthly 10 USD: hourly 1, daily 2, burn-rate limit 0.8 in 15 min."""
    return BudgetService(store, clock, Decimal(10))


def request(number: int = 0, tokens_in: int = 0, *, override: bool = False) -> BudgetRequest:
    """Costs 0.1 USD at most (1000 output tokens) plus the input."""
    return BudgetRequest(FAST, tokens_in, number.to_bytes(32), override=override)


def usage(clock: FrozenClock, cost: str) -> UsageRow:
    return UsageRow(USER, clock.now(), FAST.id, 1, 1, Decimal(cost))


async def refused(budget: BudgetService, item: BudgetRequest) -> tuple[int, str]:
    with pytest.raises(ApiError) as caught:
        await budget.reserve(item)
    return caught.value.status_code, caught.value.code


async def test_reservation_is_held_and_settled(
    budget: BudgetService, store: MemoryBudgetStore, clock: FrozenClock
) -> None:
    held = await budget.reserve(request(tokens_in=1000))
    assert held is not None
    assert held.amount == Decimal("0.11")
    assert store.reserved == {Decimal("0.11")}
    await budget.settle(held, usage(clock, "0.05"))
    status = await budget.status()
    assert {(w.spent_usd, w.reserved_usd) for w in status.windows} == {
        (Decimal("0.05"), Decimal(0))
    }
    assert {w.window: w.cap_usd for w in status.windows} == {"hourly": 1, "daily": 2, "monthly": 10}
    [total] = await budget.month_totals(USER)
    assert (total.requests, total.cost_usd) == (1, Decimal("0.05"))


async def test_a_cancelled_request_releases_everything(
    budget: BudgetService, store: MemoryBudgetStore
) -> None:
    await budget.settle(await budget.reserve(request()), None)
    assert store.reserved == {Decimal(0)}
    assert store.ledger == []


async def test_preflight_rejection_counts_parallel_reservations(
    budget: BudgetService, store: MemoryBudgetStore
) -> None:
    results = await asyncio.gather(
        *(budget.reserve(request(n)) for n in range(12)), return_exceptions=True
    )
    assert sum(isinstance(item, Reservation) for item in results) == 10
    assert {e.code for e in results if isinstance(e, ApiError)} == {"BUDGET_EXCEEDED"}
    assert store.reserved == {Decimal(1)}
    assert await refused(budget, request(99)) == (402, "BUDGET_EXCEEDED")
    assert await budget.reserve(request(99, override=True)) is not None


async def test_a_new_hour_opens_a_new_window(
    budget: BudgetService, store: MemoryBudgetStore, clock: FrozenClock
) -> None:
    held = [await budget.reserve(request(n)) for n in range(10)]
    clock.advance(3600)
    assert await budget.reserve(request(50)) is not None
    for item in held:
        await budget.settle(item, None)
    assert store.rows["hourly", window_starts(clock.now())["hourly"]].reserved == Decimal("0.1")
    await budget.release_orphans()
    assert store.reserved == {Decimal(0)}


async def test_without_a_budget_every_priced_request_is_refused(
    store: MemoryBudgetStore, clock: FrozenClock
) -> None:
    assert await refused(BudgetService(store, clock, Decimal(0)), request()) == (
        402,
        "BUDGET_EXCEEDED",
    )


async def test_burn_rate_trips_and_a_reset_closes(
    budget: BudgetService, store: MemoryBudgetStore, clock: FrozenClock
) -> None:
    await budget.settle(await budget.reserve(request(1)), usage(clock, "0.8"))
    assert (await budget.status()).trips == []
    clock.advance(60)
    await budget.settle(await budget.reserve(request(2)), usage(clock, "0.01"))
    assert (await budget.status()).trips == ["burn_rate"]
    # Also with an override, and also after a restart: only a reset closes the circuit.
    fresh = BudgetService(store, clock, Decimal(10))
    assert await refused(fresh, request(3, override=True)) == (503, "BUDGET_CIRCUIT_OPEN")
    assert await budget.reset(USER) == ["burn_rate"]
    clock.advance(1)
    held = await budget.reserve(request(3))
    await budget.settle(held, usage(clock, "0.01"))
    assert (await budget.status()).trips == []
    assert [(e.action.value, e.target) for e in store.events] == [
        ("budget.tripped", "burn_rate"),
        ("budget.reset", "burn_rate"),
    ]


async def test_spending_older_than_15_minutes_is_not_burn(
    budget: BudgetService, clock: FrozenClock
) -> None:
    await budget.settle(await budget.reserve(request(1)), usage(clock, "0.8"))
    clock.advance(15 * 60)
    await budget.settle(await budget.reserve(request(2)), usage(clock, "0.1"))
    assert (await budget.status()).trips == []


async def test_the_third_identical_payload_in_60_seconds_trips(
    budget: BudgetService, clock: FrozenClock
) -> None:
    await budget.reserve(request(7))
    clock.advance(29)
    await budget.reserve(request(7))
    clock.advance(30)
    assert await refused(budget, request(7)) == (503, "BUDGET_CIRCUIT_OPEN")
    assert await refused(budget, request(8)) == (503, "BUDGET_CIRCUIT_OPEN")
    await budget.reset(None)
    assert await budget.reserve(request(7)) is not None


async def test_slow_repeats_and_user_repeats_are_no_loop(
    budget: BudgetService, clock: FrozenClock
) -> None:
    for _ in range(4):
        await budget.reserve(request(7))
        clock.advance(30)
    for _ in range(4):
        await budget.reserve(replace(request(8), user_repeat=True, override=True))


async def test_local_profiles_are_unaffected(
    budget: BudgetService, store: MemoryBudgetStore, clock: FrozenClock
) -> None:
    async with store.begin() as tx:
        await tx.trip("burn_rate", clock.now())
    for _ in range(5):
        assert await budget.reserve(BudgetRequest(LOCAL, 10**6, b"x" * 32)) is None
    await budget.settle(None, UsageRow(USER, clock.now(), LOCAL.id, 5, 5, LOCAL.cost(5, 5)))
    assert store.rows == {}
    assert store.ledger[0].cost_usd == 0


def test_window_starts() -> None:
    now = datetime(2026, 2, 28, 23, 59, 59, tzinfo=UTC)
    assert window_starts(now) == {
        "hourly": datetime(2026, 2, 28, 23, tzinfo=UTC),
        "daily": datetime(2026, 2, 28, tzinfo=UTC),
        "monthly": datetime(2026, 2, 1, tzinfo=UTC),
    }
    assert window_starts(now + timedelta(seconds=1))["monthly"].month == 3


def test_costs_are_rounded_up() -> None:
    cheap = replace(FAST, price_in=Decimal("0.00000001"), price_out=Decimal("0.00000001"))
    assert cheap.cost(1, 0) == Decimal("0.000001")
    assert cheap.cost(0, 0) == 0
