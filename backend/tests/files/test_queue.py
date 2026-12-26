"""Worker queue tests (D2): claim, decrypt, heartbeat, backoff, fail-closed."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from app.core.clock import FrozenClock
from app.core.crypto.columns import JSONValue
from app.core.crypto.registry import KeyService
from app.services.files.jobs import JobSender
from app.services.files.store import JOB_PROCESS, JOB_PURGE, JobQueue, JobRecord
from app.services.files.vault import Vault, VaultUnavailableError
from app.workers.purge import build_handlers
from app.workers.queue import Handler, JobContext, RetryableJobError, WorkerLoop
from tests.core.crypto.fakes import MemoryKeyStore
from tests.files.fakes import MemoryFileStore, MemoryJobQueue


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()


async def enqueue(
    queue: JobQueue, keys: KeyService, kind: str, payload: dict[str, JSONValue]
) -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    await JobSender(queue, keys, clock, uuid.uuid4).send(kind, payload)


def make_loop(
    queue: MemoryJobQueue,
    files: MemoryFileStore,
    keys: KeyService,
    clock: FrozenClock,
    handlers: dict[str, Handler],
) -> WorkerLoop:
    async def idle_sleep(seconds: float) -> None:
        """Waiting moves the clock, so a backoff becomes due."""
        clock.advance(seconds)
        await asyncio.sleep(0)

    return WorkerLoop(
        queue=queue,
        files=files,
        keys=keys,
        clock=clock,
        sleep=idle_sleep,
        handlers=handlers,
        new_id=uuid.uuid4,
    )


async def test_jobs_are_claimed_decrypted_and_finished(
    keys: KeyService, clock: FrozenClock
) -> None:
    queue = MemoryJobQueue()
    files = MemoryFileStore()
    file_id = uuid.uuid4()
    await enqueue(queue, keys, JOB_PROCESS, {"file_id": str(file_id), "mime": "image/png"})
    seen: list[JobContext] = []
    stop = asyncio.Event()

    async def handler(context: JobContext) -> None:
        seen.append(context)
        stop.set()

    processed = await make_loop(queue, files, keys, clock, {JOB_PROCESS: handler}).run(stop)
    assert [context.payload for context in seen] == [{"file_id": str(file_id), "mime": "image/png"}]
    assert processed == 1
    job = next(iter(queue.jobs.values()))
    assert (job.state, job.attempts) == ("DONE", 1)


async def test_retryable_failure_backs_off_and_retries(
    keys: KeyService, clock: FrozenClock
) -> None:
    queue = MemoryJobQueue()
    files = MemoryFileStore()
    await enqueue(queue, keys, JOB_PROCESS, {"file_id": "x"})
    stop = asyncio.Event()
    calls: list[int] = []

    async def flaky(context: JobContext) -> None:
        calls.append(context.job_id.int)
        if len(calls) == 1:
            raise RetryableJobError
        stop.set()

    await make_loop(queue, files, keys, clock, {JOB_PROCESS: flaky}).run(stop)
    assert len(calls) == 2
    job = next(iter(queue.jobs.values()))
    assert (job.state, job.attempts) == ("DONE", 2)


async def test_non_retryable_failure_is_error_not_a_silent_skip(
    keys: KeyService, clock: FrozenClock
) -> None:
    queue = MemoryJobQueue()
    files = MemoryFileStore()
    await enqueue(queue, keys, JOB_PROCESS, {"file_id": "x"})
    stop = asyncio.Event()

    async def broken(context: JobContext) -> None:
        raise ValueError("boom")

    async def stop_soon(seconds: float) -> None:
        stop.set()

    loop = WorkerLoop(
        queue=queue,
        files=files,
        keys=keys,
        clock=clock,
        sleep=stop_soon,
        handlers={JOB_PROCESS: broken},
        new_id=uuid.uuid4,
    )
    await loop.run(stop)
    job = next(iter(queue.jobs.values()))
    assert job.state == "ERROR"


async def test_purge_handler_removes_bytes(tmp_path: Path, keys: KeyService) -> None:
    queue = MemoryJobQueue()
    files = MemoryFileStore()
    vault = Vault(tmp_path, keys)
    object_key = "q/" + "ab" * 16
    (tmp_path / "q").mkdir(parents=True, exist_ok=True)
    (tmp_path / "q" / object_key[2:]).write_bytes(b"bytes")
    files.queued_keys.add(object_key)
    await enqueue(queue, keys, JOB_PURGE, {})
    stop = asyncio.Event()

    async def stop_soon(seconds: float) -> None:
        stop.set()

    clock = FrozenClock(datetime(2026, 1, 2, tzinfo=UTC))
    loop = WorkerLoop(
        queue=queue,
        files=files,
        keys=keys,
        clock=clock,
        sleep=stop_soon,
        handlers={JOB_PURGE: build_handlers(vault)[JOB_PURGE]},
        new_id=uuid.uuid4,
    )
    await loop.run(stop)
    assert not (tmp_path / "q" / object_key[2:]).exists()
    assert files.queued_keys == set()
    assert next(iter(queue.jobs.values())).state == "DONE"


async def test_stale_lock_is_reclaimed(keys: KeyService) -> None:
    """A worker that died mid-job releases the job after the stale window."""
    queue = MemoryJobQueue()
    await enqueue(queue, keys, JOB_PURGE, {})
    first = await queue.claim(
        kinds=(JOB_PURGE,), worker="dead-worker", now=datetime(2026, 1, 2, tzinfo=UTC)
    )
    assert first is not None
    later = datetime(2026, 1, 2, 0, 10, tzinfo=UTC)
    second = await queue.claim(
        kinds=(JOB_PURGE,), worker="worker-2", now=later, stale_after_s=300.0
    )
    assert second is not None
    assert second.attempts == 2
    fresh = await queue.claim(kinds=(JOB_PURGE,), worker="worker-3", now=later, stale_after_s=300.0)
    assert fresh is None, "a locked running job must not be double-claimed inside the window"


class FlakyQueue(MemoryJobQueue):
    """A database that is gone for some calls of one method."""

    def __init__(self, method: str, failures: int) -> None:
        super().__init__()
        self.method = method
        self.failures = failures

    def fail_now(self, method: str) -> None:
        if method == self.method and self.failures:
            self.failures -= 1
            raise OperationalError("statement", {}, Exception("synthetic"))

    async def claim(
        self, *, kinds: tuple[str, ...], worker: str, now: datetime, stale_after_s: float = 300.0
    ) -> JobRecord | None:
        self.fail_now("claim")
        return await super().claim(kinds=kinds, worker=worker, now=now, stale_after_s=stale_after_s)

    async def finish(self, job_id: uuid.UUID, *, state: str, attempts: int) -> bool:
        self.fail_now("finish")
        return await super().finish(job_id, state=state, attempts=attempts)


@pytest.mark.parametrize(("method", "runs"), [("claim", 1), ("finish", 2)])
async def test_the_loop_outlives_the_database_and_loses_no_job(
    keys: KeyService, clock: FrozenClock, method: str, runs: int
) -> None:
    """CH-4: a job whose end could not be stored is claimed again after the stale window."""
    queue = FlakyQueue(method, failures=1 if method == "finish" else 3)
    await enqueue(queue, keys, JOB_PROCESS, {"file_id": "x"})
    stop = asyncio.Event()
    calls: list[int] = []

    async def handler(context: JobContext) -> None:
        calls.append(context.job_id.int)
        if len(calls) == runs:
            stop.set()

    await make_loop(queue, MemoryFileStore(), keys, clock, {JOB_PROCESS: handler}).run(stop)
    assert (len(calls), queue.failures) == (runs, 0)
    assert [job.state for job in queue.jobs.values()] == ["DONE"]


async def test_a_failing_volume_is_tried_again_with_backoff(
    keys: KeyService, clock: FrozenClock
) -> None:
    queue = MemoryJobQueue()
    await enqueue(queue, keys, JOB_PROCESS, {"file_id": "x"})
    stop = asyncio.Event()
    times: list[float] = []

    async def handler(context: JobContext) -> None:
        times.append(clock.monotonic())
        if len(times) < 3:
            raise VaultUnavailableError("synthetic")
        stop.set()

    await make_loop(queue, MemoryFileStore(), keys, clock, {JOB_PROCESS: handler}).run(stop)
    first, second, third = times
    assert second - first >= 30
    assert third - second >= 60
    assert [job.state for job in queue.jobs.values()] == ["DONE"]
