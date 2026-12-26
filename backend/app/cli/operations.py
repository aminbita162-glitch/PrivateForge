"""pfctl operations (Phase 16 D5): the host side of dual control (ADR-017, RB-10).

- set-key: registers the public offline key; needs the KEK. A key that exists is replaced only
  with an executed escrow_regeneration, or with break-glass.
- claim: spends an authorization for work of the host, such as the backup policy.
- execute: carries out a global purge or a TOTP disable that is authorized already.
- break-glass: an authorization without cooldown and signature; needs the KEK and leaves an
  audit row and an alert.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Final

from app.cli.admin import AdminError, _write_line
from app.core.crypto.aead import CryptoError
from app.core.errors import ApiError
from app.services.operations.minisign import PublicKey, SignatureError
from app.services.operations.model import (
    PHRASES,
    Kind,
    OperationRecord,
    Params,
    ParamsError,
    State,
    parse_params,
)
from app.services.operations.service import DualControl

OPERATION_COMMANDS: Final = frozenset({"operations"})
_MAX_KEY: Final = 1000
type Work = Callable[[uuid.UUID], Awaitable[str]]


def _stdin() -> str:
    return sys.stdin.read(_MAX_KEY)


@dataclass
class OperationContext:
    """The keys are unlocked, so the KEK is proven for every command."""

    control: DualControl
    owner: uuid.UUID | None
    #: What `execute` can do; the answer is a line for the operator.
    work: Mapping[Kind, Work]
    read: Callable[[], str] = _stdin
    out: Callable[[str], None] = _write_line

    @property
    def user(self) -> uuid.UUID:
        if self.owner is None:
            msg = "there is no owner yet (pfctl admin bootstrap)"
            raise AdminError(msg)
        return self.owner


def add_operation_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser("operations", help="dual control (RB-10)")
    actions = parser.add_subparsers(dest="operations_command", required=True)
    actions.add_parser("list", help="the newest operations and their states")
    key = actions.add_parser("set-key", help="public minisign key on stdin")
    key.add_argument("--operation", type=uuid.UUID, help="needed to replace a key")
    actions.add_parser("cancel", help="stop an operation").add_argument(
        "--id", type=uuid.UUID, required=True
    )
    for name, text in (
        ("claim", "spend an authorization for work of the host"),
        ("check", "was exactly this approved and carried out?"),
        ("execute", "global purge or TOTP disable"),
        ("break-glass", "authorize without waiting"),
    ):
        action = actions.add_parser(name, help=text)
        action.add_argument("--kind", required=True, type=Kind, choices=list(Kind))
        action.add_argument("--params", default="{}", help="JSON object")
        if name == "break-glass":
            action.add_argument("--confirm", required=True, help="the phrase of this kind")
            action.add_argument("--dry-run", action="store_true")
        else:
            action.add_argument("--id", type=uuid.UUID, required=True)


def _params(args: argparse.Namespace) -> Params:
    try:
        values = json.loads(args.params)
    except json.JSONDecodeError:
        values = None
    if not isinstance(values, dict):
        msg = "--params is no JSON object"
        raise AdminError(msg)
    return parse_params(args.kind, values)


def _line(row: OperationRecord) -> str:
    return (
        f"{row.id} {row.kind} {row.state} requested={row.requested_at:%Y-%m-%dT%H:%MZ}"
        f" executes={row.executes_at:%Y-%m-%dT%H:%MZ}"
    )


async def _set_key(args: argparse.Namespace, ctx: OperationContext) -> None:
    key = PublicKey.parse(ctx.read())
    known = await ctx.control.public_key(ctx.user)
    if known is not None:
        if args.operation is None:
            msg = "a key exists; replacing it needs --operation (escrow_regeneration)"
            raise AdminError(msg)
        kind = Kind.ESCROW_REGENERATION
        await ctx.control.claim(args.operation, kind, parse_params(kind, {}), host=True)
    await ctx.control.settings.set_offline_key(ctx.user, key.text)
    ctx.out(f"pfctl operations set-key: key {key.label} authorizes from now on")


async def _run(args: argparse.Namespace, ctx: OperationContext) -> int:
    name = args.operations_command
    if name == "list":
        for row in await ctx.control.all():
            ctx.out(_line(row))
    elif name == "set-key":
        await _set_key(args, ctx)
    elif name == "cancel":
        await ctx.control.cancel(args.id, None)
        ctx.out("pfctl operations cancel: cancelled")
    elif name == "claim":
        await ctx.control.claim(args.id, args.kind, _params(args), host=True)
        ctx.out(f"pfctl operations claim: {args.kind} may be carried out once, now")
    elif name == "check":
        if not await ctx.control.executed(args.id, args.kind, _params(args)):
            msg = "no such approved operation"
            raise AdminError(msg)
        ctx.out("pfctl operations check: approved")
    elif name == "execute":
        work = ctx.work.get(args.kind)
        if work is None:
            msg = "this kind is carried out by another command (RB-10)"
            raise AdminError(msg)
        await ctx.control.claim(args.id, args.kind, _params(args), host=True)
        ctx.out(f"pfctl operations execute: {await work(ctx.user)}")
    else:
        await _break_glass(args, ctx)
    return 0


async def _break_glass(args: argparse.Namespace, ctx: OperationContext) -> None:
    params = _params(args)
    if args.dry_run:
        if args.confirm != PHRASES[args.kind]:
            raise ApiError(422, "CONFIRMATION_WRONG")
        ctx.out(f"pfctl operations break-glass: dry-run: would authorize {args.kind}")
        return
    row = await ctx.control.break_glass(ctx.owner, args.kind, params, args.confirm)
    ctx.out(f"pfctl operations break-glass: {State.AUTHORIZED} {args.kind}")
    ctx.out(str(row.id))


async def run_operation_command(args: argparse.Namespace, ctx: OperationContext) -> int:
    """Dispatch; expected errors => exit 1 with a safe line."""
    try:
        return await _run(args, ctx)
    except (AdminError, ParamsError, SignatureError) as exc:
        reason = str(exc)
    except ApiError as exc:
        reason = exc.code
    except CryptoError as exc:
        reason = type(exc).__name__
    ctx.out(f"pfctl operations {args.operations_command}: FAILED: {reason}")
    return 1
