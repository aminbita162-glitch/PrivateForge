from __future__ import annotations

import io
import json
import threading
from pathlib import Path

import pytest

from app.core.clock import FrozenClock
from app.core.logging import configure_logging
from app.workers.main import (
    HEARTBEAT_MAX_AGE_S,
    heartbeat_is_fresh,
    main,
    run,
    write_heartbeat,
)


def test_heartbeat_roundtrip(tmp_path: Path, clock: FrozenClock) -> None:
    beat = tmp_path / "heartbeat"
    write_heartbeat(beat, clock)
    assert heartbeat_is_fresh(beat, clock)
    assert not (tmp_path / "heartbeat.tmp").exists()


def test_heartbeat_goes_stale(tmp_path: Path, clock: FrozenClock) -> None:
    beat = tmp_path / "heartbeat"
    write_heartbeat(beat, clock)
    clock.advance(HEARTBEAT_MAX_AGE_S)
    assert heartbeat_is_fresh(beat, clock)
    clock.advance(0.5)
    assert not heartbeat_is_fresh(beat, clock)


@pytest.mark.parametrize("content", ["", "not-a-number", "nan"])
def test_unparsable_heartbeat_is_unhealthy(
    tmp_path: Path, clock: FrozenClock, content: str
) -> None:
    beat = tmp_path / "heartbeat"
    beat.write_text(content, encoding="ascii")
    assert not heartbeat_is_fresh(beat, clock)


def test_missing_heartbeat_is_unhealthy(tmp_path: Path, clock: FrozenClock) -> None:
    assert not heartbeat_is_fresh(tmp_path / "absent", clock)


def test_heartbeat_from_the_future_is_unhealthy(tmp_path: Path, clock: FrozenClock) -> None:
    beat = tmp_path / "heartbeat"
    beat.write_text(repr(clock.monotonic() + 5.0), encoding="ascii")
    assert not heartbeat_is_fresh(beat, clock)


def test_run_stops_when_requested(
    tmp_path: Path, clock: FrozenClock, log_stream: io.StringIO
) -> None:
    configure_logging(stream=log_stream, clock=clock)
    stop = threading.Event()
    stop.set()
    beats = run(stop, clock, path=tmp_path / "heartbeat", interval_s=0.0)
    assert beats == 1
    assert heartbeat_is_fresh(tmp_path / "heartbeat", clock)
    events = [json.loads(line)["event"] for line in log_stream.getvalue().splitlines()]
    assert events == ["worker.started", "worker.stopped"]


def test_check_mode_exit_codes(tmp_path: Path, clock: FrozenClock) -> None:
    beat = tmp_path / "heartbeat"
    assert main(["--check", "--heartbeat", str(beat)], clock=clock) == 1
    write_heartbeat(beat, clock)
    assert main(["--check", "--heartbeat", str(beat)], clock=clock) == 0
