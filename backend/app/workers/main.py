"""Worker process (Phase 3 heartbeat + Phase 12 job queue).

Two modes:
- heartbeat only (default): the Phase 3 loop that keeps the container
  healthcheck honest when no queue is configured.
- queue mode (PF_WORKER_QUEUE=true): the job loop of Phase 12 D2. The
  heartbeat is a task of the same event loop, so a wedged loop stops beating
  and the container turns unhealthy. While the keys are not there yet (before
  pfctl init-keys) the worker waits and claims nothing.

The heartbeat holds the CLOCK_MONOTONIC reading of the last beat; the
container healthcheck (``python -m app.workers.main --check``) compares it
with its own monotonic reading, so no wall-clock time is involved (ADD-21).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import FrameType
from typing import Final

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.core.crypto.unlock import KeyManager
from app.core.logging import configure_logging
from app.core.timing import Sleep, within
from app.db.engine import create_db_engine
from app.db.filestore import SqlDocumentStore, SqlFileStore, SqlJobQueue
from app.db.keystore import SqlKeyStore
from app.db.retention import SqlCleaner
from app.db.uuid7 import new_id
from app.db.vectorstore import SqlVectorStore
from app.services.files.detect import detect_mime
from app.services.files.scan import build_scanner
from app.services.files.store import JOB_PROCESS
from app.services.files.vault import Vault
from app.services.privacy.redaction import Redactor
from app.services.privacy.startup import build_engine
from app.workers.embed import Embedder, QuestionServer, alone, one_at_a_time
from app.workers.embedhost import EncoderHost
from app.workers.metrics import WorkerMetrics
from app.workers.process import FileProcessor
from app.workers.purge import build_handlers, cleanup_handlers
from app.workers.queue import Handler, WorkerLoop
from app.workers.tempfiles import FileServer

HEARTBEAT_PATH: Final = Path("/run/pf-worker/heartbeat")
HEARTBEAT_INTERVAL_S: Final = 10.0
UNLOCK_RETRY_S: Final = 5.0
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


async def beat(clock: Clock, path: Path) -> None:
    """Heartbeat of the queue mode."""
    while True:
        write_heartbeat(path, clock)
        await asyncio.sleep(HEARTBEAT_INTERVAL_S)


async def wait_for_keys(manager: KeyManager, stop: asyncio.Event, sleep: Sleep) -> bool:
    """Unlock with the keyfile, again and again until it works; False when stopped."""
    while not stop.is_set():
        if await manager.unlock_from_keyfile():
            return True
        await within(UNLOCK_RETRY_S, stop, sleep)
    return False


@dataclass(frozen=True)
class WorkerParts:
    loop: WorkerLoop
    manager: KeyManager
    engine: AsyncEngine
    #: None when no embedding model is configured.
    encoder: EncoderHost | None
    #: Files of temporary chats.
    files: FileServer


def build_parts(settings: Settings, clock: Clock) -> WorkerParts:
    """The production worker: SQL stores, the vault, the redactor and the D2 handlers."""
    engine = create_db_engine(settings)
    keys = KeyService(SqlKeyStore(engine))
    manager = KeyManager(keys, settings)
    vault = Vault(settings.files_dir, keys)
    process = FileProcessor(
        vault=vault,
        documents=SqlDocumentStore(engine),
        redactor=Redactor(build_engine(settings.redactor_model), settings.pepper_file.read_bytes()),
        scanner=build_scanner(settings.clamd_socket, settings.blocked_hashes_file),
        detector=detect_mime,
        second_engine=settings.ocr_second_engine,
        metrics=WorkerMetrics(settings.worker_metrics_file),
    )
    encoder: EncoderHost | None = None
    if settings.embedding_model is not None:
        encoder = EncoderHost(settings.embedding_model, settings.embedding_dir)
    memory = asyncio.Lock()

    def guarded(handler: Handler) -> Handler:
        """One file at a time, from the queue or from a temporary chat, and without the model."""
        return one_at_a_time(memory, handler if encoder is None else alone(encoder, handler))

    handlers: dict[str, Handler] = {
        **build_handlers(vault),
        **cleanup_handlers(SqlCleaner(engine)),
        JOB_PROCESS: guarded(process),
    }
    if encoder is not None:
        handlers |= Embedder(encoder, SqlVectorStore(engine)).handlers()
    files = FileServer(
        settings.temporary_socket,
        lambda vault, documents: guarded(replace(process, vault=vault, documents=documents)),
        clock,
        new_id,
    )
    loop = WorkerLoop(
        queue=SqlJobQueue(engine),
        files=SqlFileStore(engine),
        keys=keys,
        clock=clock,
        sleep=asyncio.sleep,
        handlers=handlers,
        new_id=new_id,
        worker_name=f"{os.uname().nodename}:{uuid.uuid4().hex[:8]}",
    )
    return WorkerParts(loop, manager, engine, encoder, files)


async def run_queue(settings: Settings, clock: Clock) -> int:
    """Unlock the keys, run the loop until SIGTERM/SIGINT, then dispose."""
    parts = build_parts(settings, clock)
    questions: QuestionServer | None = None
    if parts.encoder is not None:
        questions = QuestionServer(parts.encoder, settings.embedding_socket)
    stop = asyncio.Event()

    running = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        running.add_signal_handler(signum, stop.set)
    beating = asyncio.create_task(beat(clock, HEARTBEAT_PATH))
    try:
        if questions is not None:
            await questions.start()
        await parts.files.start()
        if await wait_for_keys(parts.manager, stop, asyncio.sleep):
            await parts.loop.run(stop)
        return 0
    finally:
        beating.cancel()
        await parts.files.stop()
        if questions is not None:
            await questions.stop()
        if parts.encoder is not None:
            await parts.encoder.close()
        await parts.manager.stop()
        await parts.engine.dispose()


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
    settings = Settings()
    if settings.worker_queue:
        return asyncio.run(run_queue(settings, resolved_clock))
    stop = threading.Event()

    def _request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    run(stop, resolved_clock, path=args.heartbeat)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
