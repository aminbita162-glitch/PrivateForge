"""pfctl models and budget commands (Phase 7 D1, D3).

- models list | set | enable | disable: the only way to set model ids and prices (OD-10).
- models check: is the local model server up, are its models installed, can they see images?
- budget status | reset: the budget circuit breaker; a reset needs the KEK (host access).
"""

from __future__ import annotations

import argparse
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from app.cli.admin import AdminError, _write_line
from app.core.crypto.aead import CryptoError
from app.services.audit import Action, AuditEvent
from app.services.providers.local import LocalProvider
from app.services.providers.registry import UNSET, ModelProfile, ProfileStore, enable_problems
from app.services.usage.budget import BudgetService, describe

OPS_COMMANDS: Final = frozenset({"models", "budget"})


@dataclass
class OpsContext:
    profiles: ProfileStore
    budget: BudgetService
    #: Raises unless the configured KEK opens the key registry.
    prove_kek: Callable[[], Awaitable[None]]
    out: Callable[[str], None] = _write_line
    local: LocalProvider = field(default_factory=LocalProvider)


def _price(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation:
        msg = "not a decimal number"
        raise argparse.ArgumentTypeError(msg) from None


def add_ops_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `models` and `budget` on the pfctl parser."""
    models = subparsers.add_parser("models", help="model profiles")
    actions = models.add_subparsers(dest="ops_command", required=True)
    actions.add_parser("list", help="show every profile")
    actions.add_parser("check", help="probe the local model server and its models")
    for name, text in (
        ("set", "set model id, limits and prices of a profile"),
        ("enable", "enable a complete profile"),
        ("disable", "disable a profile"),
    ):
        parser = actions.add_parser(name, help=text)
        parser.add_argument("--profile", required=True, help="display name, e.g. Fast")
        if name == "set":
            parser.add_argument("--model-id")
            parser.add_argument("--api-flavor", choices=("responses", "chat_completions"))
            parser.add_argument("--context-window", type=int)
            parser.add_argument("--max-output-tokens", type=int)
            parser.add_argument("--price-in", type=_price, help="USD per input token")
            parser.add_argument("--price-out", type=_price, help="USD per output token")
            parser.add_argument("--reasoning", choices=("yes", "no"))
    budget = subparsers.add_parser("budget", help="budget circuit breaker")
    steps = budget.add_subparsers(dest="ops_command", required=True)
    steps.add_parser("status", help="caps, spending and circuit state")
    steps.add_parser("reset", help="close an open circuit (needs the KEK)")


def _line(profile: ModelProfile) -> str:
    state = "enabled" if profile.is_enabled else "disabled"
    return (
        f"{profile.display_name}: {state} provider={profile.provider} model={profile.model_id}"
        f" flavor={profile.api_flavor} context={profile.context_window}"
        f" max_output={profile.max_output_tokens or None} reasoning={profile.reasoning}"
        f" price_in={_plain(profile.price_in)} price_out={_plain(profile.price_out)}"
    )


def _plain(price: Decimal | None) -> str:
    return "None" if price is None else f"{price:f}"


def _changed(profile: ModelProfile, args: argparse.Namespace) -> ModelProfile:
    names = ("model_id", "api_flavor", "context_window", "price_in", "price_out")
    changes: dict[str, Any] = {
        name: getattr(args, name) for name in names if getattr(args, name) is not None
    }
    params = dict(profile.params)
    if args.max_output_tokens is not None:
        params["max_output_tokens"] = args.max_output_tokens
    if args.reasoning is not None:
        params["reasoning"] = args.reasoning == "yes"
    return replace(profile, **changes, params=params)


async def _check_local(profiles: list[ModelProfile], ctx: OpsContext) -> None:
    """Health probe; stores the vision capability that the server reports."""
    if not await ctx.local.healthy():
        msg = "the local model server does not answer"
        raise AdminError(msg)
    ctx.out("local model server: ok")
    for item in profiles:
        if item.provider != "local" or item.model_id == UNSET:
            continue
        vision = await ctx.local.supports_vision(item.model_id)
        if vision is None:
            msg = f"model {item.model_id} is not installed"
            raise AdminError(msg)
        if vision is not item.supports_vision:
            event = AuditEvent(Action.POLICY_CHANGE, target=str(item.id))
            await ctx.profiles.save(replace(item, supports_vision=vision), event)
        ctx.out(f"{item.display_name}: model={item.model_id} vision={'yes' if vision else 'no'}")


async def _models(args: argparse.Namespace, ctx: OpsContext) -> None:
    profiles = await ctx.profiles.list()
    if args.ops_command == "check":
        await _check_local(profiles, ctx)
        return
    if args.ops_command == "list":
        for item in profiles:
            ctx.out(_line(item))
        return
    found = [p for p in profiles if p.display_name.casefold() == args.profile.casefold()]
    if len(found) != 1:
        msg = "no such profile"
        raise AdminError(msg)
    profile = found[0]
    if args.ops_command == "set":
        profile = _changed(profile, args)
        problems = enable_problems(profile)
        # A value that is present must be valid even while the profile is incomplete.
        problems = [p for p in problems if profile.is_enabled or "not set" not in p]
        if profile.max_output_tokens == 0 and not profile.is_enabled:
            problems = [p for p in problems if not p.startswith("max output")]
    elif args.ops_command == "enable":
        profile = replace(profile, is_enabled=True)
        problems = enable_problems(profile)
    else:
        profile, problems = replace(profile, is_enabled=False), []
    if problems:
        raise AdminError("; ".join(problems))
    await ctx.profiles.save(profile, AuditEvent(Action.POLICY_CHANGE, target=str(profile.id)))
    ctx.out(_line(profile))


async def _budget(args: argparse.Namespace, ctx: OpsContext) -> None:
    if args.ops_command == "reset":
        await ctx.prove_kek()
        reasons = await ctx.budget.reset(None)
        ctx.out(f"pfctl budget reset: circuit closed (was open for: {', '.join(reasons) or '-'})")
        return
    for line in describe(await ctx.budget.status()):
        ctx.out(line)


async def run_ops_command(args: argparse.Namespace, ctx: OpsContext) -> int:
    """Dispatch; expected errors => exit 1 with a safe line."""
    try:
        await (_models if args.command == "models" else _budget)(args, ctx)
    except AdminError as exc:
        ctx.out(f"pfctl {args.command} {args.ops_command}: FAILED: {exc}")
        return 1
    except CryptoError as exc:
        ctx.out(f"pfctl {args.command} {args.ops_command}: FAILED: {type(exc).__name__}")
        return 1
    return 0
