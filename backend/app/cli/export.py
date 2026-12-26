"""pfctl export and pfctl import (Phase 16 D4, RB-12).

The archive goes to stdout, so it can be written to a place that the container does not see:

    docker compose --profile maintenance run --rm -T pfctl \\
        export --operation ID --recipient age1... > privateforge.age

An import needs the private key. It is read from stdin or from a file, and never stored.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

from app.cli.admin import AdminError
from app.core.crypto.aead import CryptoError
from app.core.errors import ApiError
from app.services.export.age import AgeError
from app.services.export.archive import ArchiveError
from app.services.export.importer import Importer, Report
from app.services.export.service import Exporter
from app.services.operations.model import Kind, ParamsError, parse_params
from app.services.operations.service import DualControl

EXPORT_COMMANDS: Final = frozenset({"export", "import"})
_MAX_IDENTITY: Final = 10_000


def _stderr(line: str) -> None:
    sys.stderr.write(f"{line}\n")


@dataclass
class ExportContext:
    control: DualControl
    owner: uuid.UUID | None
    exporter: Exporter
    importer: Importer
    #: Only the archive goes here.
    target: BinaryIO
    source: BinaryIO
    out: Callable[[str], None] = _stderr

    @property
    def user(self) -> uuid.UUID:
        if self.owner is None:
            msg = "there is no owner yet (pfctl admin bootstrap)"
            raise AdminError(msg)
        return self.owner


def add_export_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    export = subparsers.add_parser("export", help="encrypted archive of all content on stdout")
    export.add_argument("--operation", type=uuid.UUID, required=True, help="full_export (RB-10)")
    export.add_argument("--recipient", required=True, help="public age key (age1...)")
    restore = subparsers.add_parser("import", help="restore from an export")
    restore.add_argument("--archive", type=Path, required=True)
    restore.add_argument("--identity", type=Path, help="file with the private age key; else stdin")
    restore.add_argument("--dry-run", action="store_true", help="only check the archive")


async def _export(args: argparse.Namespace, ctx: ExportContext) -> None:
    kind = Kind.FULL_EXPORT
    params = parse_params(kind, {"recipient": args.recipient})
    await ctx.control.claim(args.operation, kind, params, host=True)
    size = 0
    async for chunk in ctx.exporter.encrypted(ctx.user, args.recipient, None):
        size += ctx.target.write(chunk)
    ctx.target.flush()
    ctx.out(f"pfctl export: {size} bytes")


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{name}={number}" for name, number in sorted(counts.items())) or "nothing"


def _show(report: Report, out: Callable[[str], None]) -> None:
    out(f"pfctl import: added {_counts(report.added)}; already there {_counts(report.kept)}")
    for file_id in report.refused:
        out(f"pfctl import: file {file_id} is not accepted by this version")
    for row_id in report.foreign:
        out(f"pfctl import: {row_id} belongs to another user")
    out("pfctl import: restart the backend, then its search knows the new texts")


async def _import(args: argparse.Namespace, ctx: ExportContext) -> None:
    identity = (
        ctx.source.read(_MAX_IDENTITY)
        if args.identity is None
        else args.identity.read_bytes()[:_MAX_IDENTITY]
    )
    if args.dry_run:
        end = ctx.importer.verify(args.archive, identity)
        counts = end.model_dump(exclude={"missing"})
        ctx.out(f"pfctl import: dry-run: the archive is whole: {_counts(counts)}")
        for file_id in end.missing:
            ctx.out(f"pfctl import: file {file_id} was already lost at the export")
        return
    _show(await ctx.importer.run(ctx.user, args.archive, identity), ctx.out)


async def run_export_command(args: argparse.Namespace, ctx: ExportContext) -> int:
    """Dispatch; expected errors => exit 1 with a safe line."""
    try:
        await (_export if args.command == "export" else _import)(args, ctx)
    except (AdminError, ParamsError, ArchiveError, AgeError) as exc:
        reason = str(exc)
    except ApiError as exc:
        reason = exc.code
    except (CryptoError, OSError) as exc:
        reason = type(exc).__name__
    else:
        return 0
    ctx.out(f"pfctl {args.command}: FAILED: {reason}")
    return 1
