"""pfctl retention run (Phase 15 D5): deletes what C2 keeps for a limited time only.

Both audit chains are verified first. A chain that is broken is evidence, so nothing is deleted
then. The egress chain needs the KEK: from the keyfile, or typed in with attended unlock.
"""

from __future__ import annotations

import argparse
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final, Protocol

import structlog

from app.cli.admin import AdminError, _write_line
from app.core.crypto.aead import CryptoError
from app.services.audit import ChainReport
from app.services.privacy.attestation import EgressReport

RETENTION_COMMANDS: Final = frozenset({"retention"})

log = structlog.get_logger("app.cli.retention")


class Retention(Protocol):
    async def run(self, *, dry_run: bool) -> dict[str, int]: ...


@dataclass
class RetentionContext:
    retention: Retention
    audit: Callable[[], Awaitable[ChainReport]]
    egress: Callable[[], Awaitable[EgressReport]]
    out: Callable[[str], None] = _write_line


def add_retention_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser("retention", help="delete rows that are older than allowed")
    run = parser.add_subparsers(dest="retention_command", required=True).add_parser(
        "run", help="verify the audit chains, write checkpoints, delete old rows"
    )
    run.add_argument("--dry-run", action="store_true")


async def run_retention_command(args: argparse.Namespace, ctx: RetentionContext) -> int:
    dry_run = bool(args.dry_run)
    try:
        for name, verify in (("audit_log", ctx.audit), ("egress_audit", ctx.egress)):
            report = await verify()
            if not report.ok:
                msg = f"{name} is broken at row {report.broken_id}; nothing deleted (RB-12)"
                raise AdminError(msg)
        counts = await ctx.retention.run(dry_run=dry_run)
    except AdminError as exc:
        ctx.out(f"pfctl retention run: FAILED: {exc}")
        return 1
    except CryptoError as exc:
        ctx.out(f"pfctl retention run: FAILED: {type(exc).__name__}; nothing deleted")
        return 1
    log.info("retention.finished", dry_run=dry_run, removed=sum(counts.values()))
    verb = "dry-run: would delete" if dry_run else "deleted"
    rows = ", ".join(f"{count} of {name}" for name, count in counts.items())
    ctx.out(f"pfctl retention run: {verb} {rows}")
    return 0
