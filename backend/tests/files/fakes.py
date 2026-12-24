"""In-memory twins of the file stores (unit tests; SQL covered in tests/files)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Final

from app.core.crypto.columns import Sealed
from app.services.files.store import (
    JOB_PROCESS,
    JOB_QUEUED,
    JOB_RUNNING,
    JobRecord,
)
from app.services.temporary.stores import RamDocumentStore, RamFileStore

_STALE_AFTER_S: Final = 300.0


class MemoryFileStore(RamFileStore):
    """The conversations and attachments that exist are what a test says."""

    def __init__(self) -> None:
        super().__init__()
        self.attached_ids: set[uuid.UUID] = set()
        #: (user, conversation) pairs that exist.
        self.conversations: set[tuple[uuid.UUID, uuid.UUID]] = set()

    async def owns_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> bool:
        return (user_id, conversation_id) in self.conversations

    async def attached(self, file_id: uuid.UUID) -> bool:
        return file_id in self.attached_ids


class MemoryDocumentStore(RamDocumentStore):
    """DocumentStore protocol."""


class MemoryJobQueue:
    """JobQueue protocol over JobRecord values, with stale-lock reclaim."""

    def __init__(self) -> None:
        self.jobs: dict[uuid.UUID, JobRecord] = {}
        self.claim_order: list[uuid.UUID] = []

    async def enqueue(
        self, job_id: uuid.UUID, *, kind: str, payload_enc: Sealed, run_at: datetime
    ) -> None:
        self.jobs[job_id] = JobRecord(
            id=job_id,
            kind=kind,
            payload_enc=payload_enc,
            state=JOB_QUEUED,
            attempts=0,
            run_at=run_at,
            locked_by=None,
            locked_at=None,
            last_error=None,
        )

    async def claim(
        self,
        *,
        kinds: tuple[str, ...],
        worker: str,
        now: datetime,
        stale_after_s: float = _STALE_AFTER_S,
    ) -> JobRecord | None:
        stale = now - timedelta(seconds=stale_after_s)
        candidates = [job for job in self.jobs.values() if job.kind in kinds]
        for job in sorted(candidates, key=lambda item: item.run_at):
            runnable = job.state == JOB_QUEUED and job.run_at <= now
            stale_running = (
                job.state == JOB_RUNNING and job.locked_at is not None and job.locked_at < stale
            )
            if not (runnable or stale_running):
                continue
            claimed = replace(
                job, state=JOB_RUNNING, locked_by=worker, locked_at=now, attempts=job.attempts + 1
            )
            self.jobs[job.id] = claimed
            self.claim_order.append(job.id)
            return claimed
        return None

    async def heartbeat(self, job_id: uuid.UUID, worker: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.state != JOB_RUNNING or job.locked_by != worker:
            return False
        refreshed = job.locked_at or job.run_at
        self.jobs[job_id] = replace(job, locked_at=refreshed + timedelta(seconds=10))
        return True

    async def finish(self, job_id: uuid.UUID, *, state: str, attempts: int) -> bool:
        job = self.jobs.get(job_id)
        if job is None:
            return False
        self.jobs[job_id] = replace(
            job, state=state, attempts=attempts, locked_by=None, locked_at=None
        )
        return True

    async def fail(
        self, job_id: uuid.UUID, *, attempts: int, retry_at: datetime, error: str
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None:
            return False
        self.jobs[job_id] = replace(
            job,
            state=JOB_QUEUED,
            attempts=attempts,
            run_at=retry_at,
            locked_by=None,
            locked_at=None,
            last_error=error[:500],
        )
        return True

    async def queue_depth(self, kinds: tuple[str, ...]) -> int:
        return sum(
            1
            for job in self.jobs.values()
            if job.kind in kinds and job.state in (JOB_QUEUED, JOB_RUNNING)
        )


def process_job(queue: MemoryJobQueue) -> tuple[uuid.UUID, Sealed]:
    """Id and sealed payload of the first file.process job."""
    for job in queue.jobs.values():
        if job.kind == JOB_PROCESS and job.payload_enc is not None:
            return job.id, job.payload_enc
    msg = "no file.process job"
    raise AssertionError(msg)
