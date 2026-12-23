"""In-memory twins of the file stores (unit tests; SQL covered in tests/files)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Final

from app.core.crypto.columns import Sealed
from app.services.files.store import (
    JOB_PROCESS,
    JOB_QUEUED,
    JOB_RUNNING,
    ChunkRecord,
    DocumentRecord,
    FileRecord,
    JobRecord,
)

_STALE_AFTER_S: Final = 300.0


class MemoryFileStore:
    """FileStore protocol over a dict; compare-and-set semantics included."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, FileRecord] = {}
        self.attached_ids: set[uuid.UUID] = set()
        self.queued_keys: set[str] = set()
        #: (user, conversation) pairs that exist.
        self.conversations: set[tuple[uuid.UUID, uuid.UUID]] = set()

    async def insert_file(self, row: FileRecord) -> None:
        self.rows[row.id] = row

    async def file(self, file_id: uuid.UUID) -> FileRecord | None:
        return self.rows.get(file_id)

    async def owns_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> bool:
        return (user_id, conversation_id) in self.conversations

    async def file_of_user(self, user_id: uuid.UUID, file_id: uuid.UUID) -> FileRecord | None:
        row = self.rows.get(file_id)
        return row if row is not None and row.user_id == user_id else None

    async def derived_files(self, file_id: uuid.UUID) -> list[FileRecord]:
        return [row for row in self.rows.values() if row.derived_from == file_id]

    async def set_scan(
        self, file_id: uuid.UUID, old: str, new: str, *, engine: str | None = None
    ) -> bool:
        row = self.rows.get(file_id)
        if row is None or row.scan_status != old:
            return False
        self.rows[file_id] = replace(row, scan_status=new, scan_engine=engine or row.scan_engine)
        return True

    async def set_parse(self, file_id: uuid.UUID, old: str, new: str) -> bool:
        row = self.rows.get(file_id)
        if row is None or row.parse_status != old:
            return False
        self.rows[file_id] = replace(row, parse_status=new)
        return True

    async def set_ocr_text(self, file_id: uuid.UUID, sealed: Sealed) -> bool:
        row = self.rows.get(file_id)
        if row is None:
            return False
        self.rows[file_id] = replace(row, ocr_text_enc=sealed)
        return True

    async def promote_object_key(self, file_id: uuid.UUID, old_key: str, new_key: str) -> bool:
        row = self.rows.get(file_id)
        if row is None or row.object_key != old_key or row.scan_status != "PENDING":
            return False
        self.rows[file_id] = replace(row, object_key=new_key, scan_status="CLEAN")
        return True

    async def delete_file(self, file_id: uuid.UUID) -> bool:
        row = self.rows.pop(file_id, None)
        if row is not None:
            self.queued_keys.add(row.object_key)
        return row is not None

    async def object_keys(self) -> list[str]:
        return [row.object_key for row in self.rows.values()]

    async def purge_queue(self, limit: int) -> list[str]:
        return sorted(self.queued_keys)[:limit]

    async def purged(self, object_keys: list[str]) -> None:
        self.queued_keys.difference_update(object_keys)

    async def pending_files(self, older_than: datetime) -> list[FileRecord]:
        return [
            row
            for row in self.rows.values()
            if "PENDING" in (row.scan_status, row.parse_status) and row.created_at < older_than
        ]

    async def attached(self, file_id: uuid.UUID) -> bool:
        return file_id in self.attached_ids


class MemoryDocumentStore:
    """DocumentStore protocol over lists; status moves by compare-and-set."""

    def __init__(self) -> None:
        self.documents: dict[uuid.UUID, DocumentRecord] = {}
        self.chunks: list[ChunkRecord] = []

    async def document_of_file(self, file_id: uuid.UUID) -> DocumentRecord | None:
        return next((row for row in self.documents.values() if row.file_id == file_id), None)

    async def insert_document(self, row: DocumentRecord) -> None:
        self.documents[row.id] = row

    async def add_chunks(
        self, document_id: uuid.UUID, rows: Sequence[ChunkRecord], old: str, new: str
    ) -> bool:
        document = self.documents[document_id]
        if document.status != old:
            return False
        self.documents[document_id] = replace(document, status=new)
        self.chunks += rows
        return True

    async def chunk_count(self, document_id: uuid.UUID) -> int:
        return sum(chunk.document_id == document_id for chunk in self.chunks)

    async def chunks_of_file(self, file_id: uuid.UUID, limit: int) -> list[ChunkRecord]:
        document = await self.document_of_file(file_id)
        rows = [row for row in self.chunks if document and row.document_id == document.id]
        return sorted(rows, key=lambda row: row.idx)[:limit]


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
