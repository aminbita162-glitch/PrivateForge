"""Worker process (Phase 3 placeholder): idles and keeps a heartbeat file fresh.

The heartbeat holds the CLOCK_MONOTONIC reading of the last beat; the container
healthcheck (``python -m app.workers.main --check``) compares it with its own
monotonic reading, so no wall-clock time is involved (ADD-21).
"""

from __future__ import annotations

import argparse
import os
import signal
import threading
from collections.abc import Sequence
from pathlib import Path
from types import FrameType
from typing import Final

import structlog

from app.core.clock import Clock, SystemClock
from app.core.logging import configure_logging

HEARTBEAT_PATH: Final = Path("/run/pf-worker/heartbeat")
HEARTBEAT_INTERVAL_S: Final = 10.0
HEARTBEAT_MAX_AGE_S: Final = 30.0


def write_heartbeat(path: Path, clock: Clock) -> None:
    """Atomically replace the heartbeat file with the current monotonic reading."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(repr(clock.monotonic()), encoding="ascii")
    os.replace(tmp, path)


def heartbeat_is_fresh(path: Path, clock: Clock, max_age_s: float = HEARTBEAT_MAX_AGE_S) -> bool:
    """True if the heartbeat exists, parses, and is not older than max_age_s."""
    try:
        beat = float(path.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return False
    age = clock.monotonic() - beat
    return 0.0 <= age <= max_age_s


def run(
    stop: threading.Event,
    clock: Clock,
    path: Path = HEARTBEAT_PATH,
    interval_s: float = HEARTBEAT_INTERVAL_S,
) -> int:
    """Beat until stop is set. Returns the number of beats written."""
    log = structlog.get_logger("worker")
    log.info("worker.started")
    beats = 0
    while True:
        write_heartbeat(path, clock)
        beats += 1
        if stop.wait(interval_s):
            break
    log.info("worker.stopped", beats=beats)
    return beats


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.workers.main")
    parser.add_argument("--check", action="store_true", help="exit 0 if the heartbeat is fresh")
    parser.add_argument("--heartbeat", type=Path, default=HEARTBEAT_PATH)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, clock: Clock | None = None) -> int:
    args = parse_args(argv)
    resolved_clock = clock or SystemClock()
    if args.check:
        return 0 if heartbeat_is_fresh(args.heartbeat, resolved_clock) else 1
    configure_logging(clock=resolved_clock)
    stop = threading.Event()

    def _request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    run(stop, resolved_clock, path=args.heartbeat)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
