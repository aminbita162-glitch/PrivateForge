"""pfctl alerts check (Phase 15 D3): the alert rules on the facts of this moment.

scripts/alerts.sh calls it with the facts of the host as JSON on stdin and gets the result as JSON
on stdout. Any failure is exit 1, and the script reports that the backend cannot be asked.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

import structlog
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.cli.admin import _write_line
from app.core.clock import Clock
from app.services.observability.alerts import HostFacts, evaluate
from app.services.observability.facts import EventSource, assemble
from app.services.usage.budget import BudgetStatus

ALERT_COMMANDS: Final = frozenset({"alerts"})
_MAX_INPUT: Final = 1 << 20

log = structlog.get_logger("app.cli.alerts")


def _stdin() -> str:
    return sys.stdin.read(_MAX_INPUT)


@dataclass
class AlertContext:
    clock: Clock
    source: EventSource
    budget: Callable[[], Awaitable[BudgetStatus]]
    metrics: Callable[[], str | None]
    read: Callable[[], str] = _stdin
    out: Callable[[str], None] = _write_line


def add_alert_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser("alerts", help="evaluate the alert rules")
    parser.add_subparsers(dest="alerts_command", required=True).add_parser(
        "check", help="host facts as JSON on stdin, result as JSON on stdout (scripts/alerts.sh)"
    )


async def run_alert_command(ctx: AlertContext) -> int:
    try:
        host = HostFacts.model_validate_json(ctx.read())
        now = ctx.clock.now()
        last_check = None if host.previous is None else host.previous.checked_at
        metrics = await asyncio.to_thread(ctx.metrics)
        events = await ctx.source.events(now, last_check)
        facts = assemble(now, host, events, await ctx.budget(), metrics)
    except (ValidationError, SQLAlchemyError, OSError) as exc:
        log.error("alerts.failed", error_type=type(exc).__name__)
        return 1
    result = evaluate(facts)
    log.info("alerts.checked", active=[alert.code.value for alert in result.state.alerts])
    ctx.out(result.model_dump_json())
    return 0
