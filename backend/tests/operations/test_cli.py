"""pfctl operations: the host side, with break-glass (RB-10)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field

import pytest

from app.cli.main import build_parser
from app.cli.operations import OperationContext, run_operation_command
from app.services.operations.model import COOLDOWN, PHRASES, Kind, State
from tests.operations.fakes import MemoryOperationStore, OfflineKey
from tests.operations.test_dual_control import USER, Desk, desk

__all__ = ["desk"]
POLICY = json.dumps({"keep_daily": 14, "keep_weekly": 8, "keep_monthly": 12})


@dataclass
class Console:
    desk: Desk
    ctx: OperationContext
    lines: list[str]
    done: list[uuid.UUID] = field(default_factory=list)

    @property
    def store(self) -> MemoryOperationStore:
        return self.desk.store

    async def run(self, *argv: str) -> int:
        args = build_parser().parse_args(["operations", *argv])
        return await run_operation_command(args, self.ctx)

    async def break_glass(self, kind: Kind, params: str = "{}") -> str:
        argv = ("break-glass", "--kind", kind, "--params", params, "--confirm", PHRASES[kind])
        assert await self.run(*argv) == 0
        return self.lines[-1]


@pytest.fixture
def console(desk: Desk) -> Console:
    lines: list[str] = []
    done: list[uuid.UUID] = []

    async def purge(user_id: uuid.UUID) -> str:
        done.append(user_id)
        return "gone"

    work = {Kind.GLOBAL_PURGE: purge}
    ctx = OperationContext(desk.control, USER, work, out=lines.append)
    return Console(desk, ctx, lines, done)


async def test_break_glass_purge(console: Console) -> None:
    argv = ("break-glass", "--kind", "global_purge", "--confirm")
    assert await console.run(*argv, "yes") == 1
    assert await console.run(*argv, "yes", "--dry-run") == 1
    assert await console.run(*argv, PHRASES[Kind.GLOBAL_PURGE], "--dry-run") == 0
    assert console.store.rows == {}
    operation = await console.break_glass(Kind.GLOBAL_PURGE)
    assert await console.run("execute", "--kind", "global_purge", "--id", operation) == 0
    assert (console.done, console.lines[-1]) == ([USER], "pfctl operations execute: gone")
    assert await console.run("execute", "--kind", "global_purge", "--id", operation) == 1
    assert console.lines[-1].endswith("FAILED: OPERATION_STATE")
    assert console.store.actions == ["break_glass.used", "operation.executed"]


async def test_the_backup_policy_is_claimed_and_checked(console: Console) -> None:
    operation = await console.break_glass(Kind.BACKUP_POLICY, POLICY)
    argv = ("--kind", "backup_policy", "--id", operation, "--params")
    assert await console.run("check", *argv, POLICY) == 1
    assert await console.run("claim", *argv, POLICY.replace("14", "1")) == 1
    assert console.lines[-1].endswith("PARAMS_MISMATCH")
    assert await console.run("claim", *argv, POLICY) == 0
    assert await console.run("check", *argv, POLICY) == 0
    assert await console.run("check", *argv, POLICY.replace("14", "1")) == 1
    assert await console.run("claim", *argv, "[]") == 1
    assert await console.run("claim", *argv, "{") == 1


async def test_kinds_with_a_command_of_their_own(console: Console) -> None:
    operation = await console.break_glass(Kind.KEK_ROTATION)
    assert await console.run("execute", "--kind", "kek_rotation", "--id", operation) == 1
    assert "another command" in console.lines[-1]
    assert console.store.rows[uuid.UUID(operation)].state == State.AUTHORIZED
    assert await console.run("cancel", "--id", operation) == 0
    assert await console.run("list") == 0
    assert f"{operation} kek_rotation CANCELLED" in console.lines[-1]


async def test_a_signed_operation_works_on_the_host_as_well(console: Console) -> None:
    row = await console.desk.authorized(Kind.KEK_ROTATION)
    assert await console.run("claim", "--kind", "kek_rotation", "--id", str(row.id)) == 0


async def test_the_first_key_and_its_replacement(console: Console) -> None:
    key, second = OfflineKey(), OfflineKey()
    console.ctx.owner = uuid.uuid4()
    console.ctx.read = lambda: "garbage"
    assert await console.run("set-key") == 1
    console.ctx.read = lambda: f"untrusted comment: x\n{key.public.text}\n"
    assert await console.run("set-key") == 0
    assert key.public.label in console.lines[-1]
    console.ctx.read = lambda: second.public.text
    assert await console.run("set-key") == 1
    assert "escrow_regeneration" in console.lines[-1]
    operation = await console.break_glass(Kind.ESCROW_REGENERATION)
    assert await console.run("set-key", "--operation", operation) == 0
    assert await console.desk.control.public_key(console.ctx.owner) == second.public
    console.ctx.owner = None
    assert await console.run("set-key") == 1
    assert "no owner" in console.lines[-1]


def test_the_cooldown_is_a_day() -> None:
    assert COOLDOWN.total_seconds() == 86_400
