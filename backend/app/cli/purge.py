"""pfctl purge-conversation (Phase 12 D9): the purge of the API for the host, any owner.

The KEK is needed (host access): the job for the worker is sealed with a data key. A running
backend keeps an open key of the conversation until its next restart, but no row uses it.
"""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from app.cli.admin import AdminError, _write_line
from app.core.crypto.aead import CryptoError
from app.core.errors import ApiError

PURGE_COMMANDS: Final = frozenset({"purge-conversation"})


@dataclass
class PurgeContext:
    #: Whether the conversation exists (ADD-14: --dry-run changes nothing).
    exists: Callable[[uuid.UUID], Awaitable[bool]]
    #: Unlocks the keys and purges; raises when either is impossible.
    purge: Callable[[uuid.UUID], Awaitable[None]]
    out: Callable[[str], None] = _write_line


def add_purge_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "purge-conversation", help="remove a conversation with its files and keys, for good"
    )
    parser.add_argument("--id", required=True, type=uuid.UUID, help="conversation id")
    parser.add_argument("--dry-run", action="store_true", help="only say whether it exists")


async def run_purge_command(args: argparse.Namespace, ctx: PurgeContext) -> int:
    """Dispatch; expected errors => exit 1 with a safe line."""
    if not await ctx.exists(args.id):
        ctx.out("pfctl purge-conversation: FAILED: no such conversation")
        return 1
    if args.dry_run:
        ctx.out("pfctl purge-conversation: the conversation exists; nothing was changed")
        return 0
    try:
        await ctx.purge(args.id)
    except AdminError as exc:
        ctx.out(f"pfctl purge-conversation: FAILED: {exc}")
        return 1
    except (CryptoError, ApiError) as exc:
        ctx.out(f"pfctl purge-conversation: FAILED: {type(exc).__name__}")
        return 1
    ctx.out("pfctl purge-conversation: rows and keys removed; the worker removes the bytes")
    return 0
