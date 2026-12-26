"""pfctl restore-check (Phase 16 D3, RB-04): opens samples of a restored installation."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import asdict
from typing import Final

from app.cli.admin import _write_line
from app.services.restorecheck import RestoreCheck, RestoreError

RESTORE_COMMANDS: Final = frozenset({"restore-check"})
_SAMPLES: Final = 10


def add_restore_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    check = subparsers.add_parser("restore-check", help="decrypt samples and build the index")
    check.add_argument("--samples", type=int, default=_SAMPLES)


async def run_restore_command(
    args: argparse.Namespace, check: RestoreCheck, out: Callable[[str], None] = _write_line
) -> int:
    """The last line is JSON for scripts/restore_drill.sh."""
    try:
        result = await check.run(max(1, args.samples))
    except RestoreError as exc:
        out(f"pfctl restore-check: FAILED: {exc}")
        return 1
    out(json.dumps(asdict(result)))
    return 0
