"""Worker job queue (Phase 12 D2): SKIP LOCKED claim, heartbeat, backoff.

One worker claims one job at a time; while the job runs its locked_at is
refreshed (heartbeat), and a claim whose lock is older than the stale window
is reclaimed, so a crashed worker never blocks the queue. Handlers are
idempotent: a re-run of a finished job is a no-op (compare-and-set guards on
the files rows). Retries back off exponentially; a non-retryable error sends
the job to ERROR, never a silent skip. Without a database the loop waits: a job that
was running keeps its row and is claimed again after the stale window (CH-4).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Final, Protocol
from uuid import UUID

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.clock import Clock
from app.core.crypto.columns import EncryptedJSON, JSONValue
from app.core.crypto.registry import KeyService
from app.core.timing import Sleep, within
from app.services.files.jobs import JobSender
from app.services.files.store import (
    JOB_CLEANUP,
    JOB_DONE,
    JOB_ERROR,
    JOB_RECONCILE,
    JOB_REFRESH,
    FileStore,
    JobBoard,
    JobQueue,
    JobRecord,
)
from app.services.files.vault import VaultUnavailableError

#: Stale claim window (D2: lock timeout 5 minutes).
STALE_AFTER_S: Final = 300.0
#: Job heartbeat interval while a job runs.
HEARTBEAT_S: Final = 60.0
#: Claim poll interval when the queue is empty.
POLL_S: Final = 5.0
#: Interval of the vault reconciliation and of the search for missing vectors.
RECONCILE_S: Final = 600.0
#: Queued by the loop itself, as far as there is a handler.
PERIODIC: Final = (JOB_RECONCILE, JOB_REFRESH, JOB_CLEANUP)
#: Maximum attempts before a job lands in ERROR.
MAX_ATTEMPTS: Final = 5
#: Exponential backoff base in seconds (30, 60, 120, ...).
BACKOFF_BASE_S: Final = 30.0


class RetryableJobError(Exception):
    """A job failure that may succeed later; carries no user content."""


def _cause(exc: Exception) -> str:
    """The name of the error; a RetryableJobError holds the name of the one behind it."""
    return str(exc) if isinstance(exc, RetryableJobError) and exc.args else type(exc).__name__


#: Failures of the environment, not of the job.
ENVIRONMENT_ERRORS: Final = (SQLAlchemyError, ConnectionError, VaultUnavailableError)


@dataclass(frozen=True)
class JobContext:
    """What a handler may use; the payload is already decrypted JSON."""

    job_id: UUID
    payload: dict[str, JSONValue]
    files: FileStore
    queue: JobBoard
    keys: KeyService
    clock: Clock
    new_id: Callable[[], UUID]

    @property
    def jobs(self) -> JobSender:
        return JobSender(self.queue, self.keys, self.clock, self.new_id)


class Handler(Protocol):
    async def __call__(self, context: JobContext) -> None: ...


@dataclass
class WorkerLoop:
    """The claim/heartbeat/finish state machine; run() until stop is set."""

    queue: JobQueue
    files: FileStore
    keys: KeyService
    clock: Clock
    sleep: Sleep
    handlers: Mapping[str, Handler]
    new_id: Callable[[], UUID]
    worker_name: str = "worker-1"
    poll_s: float = POLL_S
    heartbeat_s: float = HEARTBEAT_S
    stale_after_s: float = STALE_AFTER_S
    max_attempts: int = MAX_ATTEMPTS
    backoff_base_s: float = BACKOFF_BASE_S
    reconcile_s: float = RECONCILE_S
    processed: int = field(default=0)
    _next_reconcile: float = field(default=float("-inf"))

    async def run(self, stop: asyncio.Event) -> int:
        log = structlog.get_logger("worker.queue")
        log.info("worker.queue_started", jobs=list(self.handlers))
        while not stop.is_set():
            try:
                idle = not await self._step()
            except (SQLAlchemyError, OSError) as exc:
                log.warning("worker.queue_unavailable", error=type(exc).__name__)
                idle = True
            if idle:
                await within(self.poll_s, stop, self.sleep)
        log.info("worker.queue_stopped", processed=self.processed)
        return self.processed

    async def _step(self) -> bool:
        """Claim and run one job; False when nothing is due."""
        await self._schedule()
        job = await self.queue.claim(
            kinds=tuple(self.handlers),
            worker=self.worker_name,
            now=self.clock.now(),
            stale_after_s=self.stale_after_s,
        )
        if job is not None:
            await self._execute(job)
        return job is not None

    async def _schedule(self) -> None:
        """Queue the periodic jobs at the start and then once per interval (C8 D3)."""
        now = self.clock.monotonic()
        if now < self._next_reconcile:
            return
        for kind in PERIODIC:
            if kind in self.handlers and await self.queue.queue_depth((kind,)) == 0:
                await JobSender(self.queue, self.keys, self.clock, self.new_id).send(kind, {})
        self._next_reconcile = now + self.reconcile_s

    async def _execute(self, job: JobRecord) -> None:
        log = structlog.get_logger("worker.queue")
        if job.attempts > self.max_attempts:
            # Every earlier attempt died with its worker: do not kill the next one.
            await self._crash(job, RetryableJobError())
            return
        beating = asyncio.create_task(self._beat(job))
        try:
            payload = self._payload(job)
            await self.handlers[job.kind](
                JobContext(
                    job_id=job.id,
                    payload=payload,
                    files=self.files,
                    queue=self.queue,
                    keys=self.keys,
                    clock=self.clock,
                    new_id=self.new_id,
                )
            )
        except (RetryableJobError, *ENVIRONMENT_ERRORS) as exc:
            if job.attempts >= self.max_attempts:
                await self._crash(job, exc)
                return
            await self.queue.fail(
                job.id,
                attempts=job.attempts,
                retry_at=self.clock.now() + timedelta(seconds=self._backoff(job.attempts)),
                error=_cause(exc),
            )
            log.warning("worker.job_retry", job=str(job.id), kind=job.kind, error=_cause(exc))
        except Exception as exc:  # noqa: BLE001 - fail-closed: handler failure => ERROR
            await self._crash(job, exc)
        else:
            await self.queue.finish(job.id, state=JOB_DONE, attempts=job.attempts)
            self.processed += 1
            log.info("worker.job_done", job=str(job.id), kind=job.kind)
        finally:
            beating.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beating

    async def _crash(self, job: JobRecord, exc: Exception) -> None:
        """Non-retryable: the job goes to ERROR (fail-closed, never silent)."""
        log = structlog.get_logger("worker.queue")
        await self.queue.finish(job.id, state=JOB_ERROR, attempts=job.attempts)
        log.error("worker.job_error", job=str(job.id), kind=job.kind, error=type(exc).__name__)

    def _payload(self, job: JobRecord) -> dict[str, JSONValue]:
        """Decrypt the job payload (DEK_global, AAD bound to the job row)."""
        if job.payload_enc is None:
            raise RuntimeError("job without payload")
        value: JSONValue = EncryptedJSON.open(
            self.keys,
            table="jobs",
            column="payload_enc",
            row_id=job.id,
            sealed=job.payload_enc,
        )
        if not isinstance(value, dict):
            raise RuntimeError("job payload is not an object")
        return dict(value)

    def _backoff(self, attempts: int) -> float:
        return float(self.backoff_base_s * (2 ** max(0, attempts - 1)))

    async def _beat(self, job: JobRecord) -> None:
        while True:
            await self.sleep(self.heartbeat_s)
            try:
                await self.queue.heartbeat(job.id, self.worker_name)
            except (SQLAlchemyError, OSError) as exc:
                structlog.get_logger("worker.queue").warning(
                    "worker.heartbeat_failed", job=str(job.id), error=type(exc).__name__
                )
