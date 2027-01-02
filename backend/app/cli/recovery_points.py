"""List and restore saved chat branches from the local PostgreSQL store."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from dataclasses import asdict

from app.core.config import Settings
from app.core.errors import ApiError
from app.db.chatstore import SqlChatStore
from app.db.engine import create_db_engine
from app.services.chat.recovery import (
    DEFAULT_RECOVERY_LIMIT,
    MAX_RECOVERY_LIMIT,
    restore_recovery_point,
)


def _limit(value: str) -> int:
    limit = int(value)
    if not 1 <= limit <= MAX_RECOVERY_LIMIT:
        msg = f"limit must be between 1 and {MAX_RECOVERY_LIMIT}"
        raise argparse.ArgumentTypeError(msg)
    return limit


def add_recovery_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser("recovery", help="list or restore saved chat branches")
    actions = parser.add_subparsers(dest="recovery_action", required=True)
    listing = actions.add_parser("list", help="list the most recent recovery points")
    listing.add_argument("user_id", type=uuid.UUID)
    listing.add_argument("--limit", type=_limit, default=DEFAULT_RECOVERY_LIMIT)
    restore = actions.add_parser("restore", help="make a saved branch active")
    restore.add_argument("user_id", type=uuid.UUID)
    restore.add_argument("point_id", type=uuid.UUID)


async def cmd_recovery_points(args: argparse.Namespace, settings: Settings) -> int:
    if args.recovery_action == "restore":
        sys.stderr.write(f"Restore recovery point {args.point_id}? [y/N] ")
        sys.stderr.flush()
        if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
            sys.stderr.write("Restore cancelled.\n")
            return 1

    engine = create_db_engine(settings)
    store = SqlChatStore(engine, engine)
    try:
        if args.recovery_action == "list":
            points = await store.recent_recovery_points(args.user_id, args.limit)
            result = {"points": [asdict(point) for point in points]}
        else:
            result = asdict(await restore_recovery_point(store, args.user_id, args.point_id))
    except ApiError as exc:
        sys.stderr.write(exc.code + "\n")
        return 1
    finally:
        await engine.dispose()
    sys.stdout.write(json.dumps(result, default=str) + "\n")
    return 0
