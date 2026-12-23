"""pfctl models and budget, profile validation and the route policy."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from decimal import Decimal

import httpx2
import pytest

from app.cli.main import build_parser
from app.cli.ops import OpsContext, run_ops_command
from app.core.clock import FrozenClock
from app.core.crypto.registry import WrongKekError
from app.services.providers.local import LocalProvider
from app.services.providers.registry import ModelProfile, enable_problems
from app.services.usage.budget import BudgetService
from tests.usage.fakes import LOCAL, MemoryBudgetStore, MemoryProfileStore

SEED = ModelProfile(id=uuid.UUID(int=5), display_name="Fast", provider="openai")
COMPLETE = (
    "--model-id=m-1",
    "--api-flavor=responses",
    "--context-window=1000",
    "--max-output-tokens=100",
    "--price-in=0.00000125",
    "--price-out=0.00001",
)


@dataclass
class Console:
    profiles: MemoryProfileStore
    budget: BudgetService
    kek_ok: bool = True
    lines: list[str] = field(default_factory=list)
    local: LocalProvider = field(default_factory=LocalProvider)

    async def prove(self) -> None:
        if not self.kek_ok:
            raise WrongKekError

    async def run(self, *argv: str) -> int:
        ctx = OpsContext(self.profiles, self.budget, self.prove, self.lines.append, self.local)
        return await run_ops_command(build_parser().parse_args(argv), ctx)


@pytest.fixture
def console(clock: FrozenClock) -> Console:
    budget = BudgetService(MemoryBudgetStore(), clock, Decimal(10))
    return Console(MemoryProfileStore(SEED, LOCAL), budget)


async def test_set_then_enable(console: Console) -> None:
    assert await console.run("models", "enable", "--profile", "Fast") == 1
    assert "model id is not set" in console.lines[-1]
    assert await console.run("models", "set", "--profile", "fast", *COMPLETE) == 0
    assert await console.run("models", "enable", "--profile", "Fast") == 0
    row = console.profiles.rows[SEED.id]
    assert (row.is_enabled, row.model_id, row.max_output_tokens) == (True, "m-1", 100)
    assert (row.price_in, row.price_out) == (Decimal("0.00000125"), Decimal("0.00001"))
    assert [event.action.value for event in console.profiles.events] == ["policy.change"] * 2
    assert await console.run("models", "list") == 0
    assert "price_in=0.00000125" in console.lines[-2]
    assert await console.run("models", "disable", "--profile", "Fast") == 0
    assert console.profiles.rows[SEED.id].is_enabled is False


async def test_check_probes_the_local_model_server(console: Console) -> None:
    assert await console.run("models", "check") == 1
    assert "does not answer" in console.lines[-1]
    installed = True

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/show" and not installed:
            return httpx2.Response(404, json={"error": "synthetic"})
        return httpx2.Response(200, json={"capabilities": ["completion", "vision"]})

    transport = httpx2.MockTransport(handle)
    console.local = LocalProvider(
        http_client=httpx2.AsyncClient(base_url="http://ollama:11434", transport=transport)
    )
    for _ in range(2):
        assert await console.run("models", "check") == 0
        assert console.lines[-2:] == [
            "local model server: ok",
            "Local: model=synthetic-local vision=yes",
        ]
    assert console.profiles.rows[LOCAL.id].supports_vision is True
    # Only the change is saved and audited.
    assert len(console.profiles.events) == 1
    installed = False
    assert await console.run("models", "check") == 1
    assert "is not installed" in console.lines[-1]


async def test_values_can_be_set_one_at_a_time(console: Console) -> None:
    for option in (*COMPLETE, "--reasoning=yes"):
        assert await console.run("models", "set", "--profile", "Fast", option) == 0
    assert enable_problems(console.profiles.rows[SEED.id]) == []
    assert console.profiles.rows[SEED.id].reasoning is True


@pytest.mark.parametrize(
    "option",
    [
        "--price-in=0",
        "--price-in=-1",
        "--price-in=NaN",
        "--price-in=2",
        "--price-in=0.000000075",
        "--max-output-tokens=501",
        "--max-output-tokens=-1",
        "--context-window=0",
        "--model-id=bad id",
    ],
)
async def test_an_enabled_profile_refuses_bad_values(console: Console, option: str) -> None:
    await console.run("models", "set", "--profile", "Fast", *COMPLETE)
    await console.run("models", "enable", "--profile", "Fast")
    before = console.profiles.rows[SEED.id]
    assert await console.run("models", "set", "--profile", "Fast", option) == 1
    assert "FAILED" in console.lines[-1]
    assert console.profiles.rows[SEED.id] == before


async def test_unknown_profile_and_invalid_number(console: Console) -> None:
    assert await console.run("models", "disable", "--profile", "nope") == 1
    with pytest.raises(SystemExit):
        await console.run("models", "set", "--profile", "Fast", "--price-in", "x")


async def test_budget_status_and_reset(console: Console, clock: FrozenClock) -> None:
    async with console.budget.store.begin() as tx:
        await tx.trip("loop", clock.now())
    assert await console.run("budget", "status") == 0
    assert console.lines[-1] == "circuit: OPEN (loop)"
    console.kek_ok = False
    assert await console.run("budget", "reset") == 1
    assert "WrongKekError" in console.lines[-1]
    assert (await console.budget.status()).trips == ["loop"]
    console.kek_ok = True
    assert await console.run("budget", "reset") == 0
    assert await console.run("budget", "status") == 0
    assert console.lines[-1] == "circuit: closed"


def test_local_profiles_need_no_price() -> None:
    assert enable_problems(LOCAL) == []
    assert len(enable_problems(replace(LOCAL, provider="openai"))) == 3
