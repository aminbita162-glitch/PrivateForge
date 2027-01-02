"""File records and storage protocols (C8 D1).

The database side is a compare-and-set store like every other store of the
application; the object bytes live in the vault (services/files/vault.py).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from app.core.crypto.columns import Sealed

#: job kinds of the file pipeline (jobs.kind).
JOB_PROCESS: Final = "file.process"
JOB_PURGE: Final = "object.purge"
JOB_RECONCILE: Final = "vault.reconcile"
#: Vectors for one document, or for the memory items (Phase 13 D1).
JOB_EMBED: Final = "document.embed"
#: Finds rows without a vector of the configured model.
JOB_REFRESH: Final = "vectors.refresh"

#: Text parts of finished answers and expired idempotency keys (Phase 15 D5).
JOB_CLEANUP: Final = "retention.cleanup"

#: jobs.state values (D2): queued, running, done, error.
JOB_QUEUED: Final = "QUEUED"
JOB_RUNNING: Final = "RUNNING"
JOB_DONE: Final = "DONE"
JOB_ERROR: Final = "ERROR"

#: scan_status values (C2 CHECK).
SCAN_PENDING: Final = "PENDING"
SCAN_CLEAN: Final = "CLEAN"
SCAN_INFECTED: Final = "INFECTED"
SCAN_ERROR: Final = "ERROR"

#: parse_status values (C8: PENDING, COMPLETED and the UNRELIABLE block).
PARSE_PENDING: Final = "PENDING"
PARSE_COMPLETED: Final = "COMPLETED"
PARSE_UNRELIABLE: Final = "UNRELIABLE"
PARSE_ERROR: Final = "ERROR"

#: key_scope values (C2 CHECK).
SCOPE_CONVERSATION: Final = "conversation"
SCOPE_USER_GLOBAL: Final = "user_global"

#: Object name prefixes (C2): quarantine and clean halves of the vault.
QUARANTINE_PREFIX: Final = "q/"
CLEAN_PREFIX: Final = "c/"


@dataclass(frozen=True)
class FileRecord:
    """One row of the files table; encrypted columns stay sealed."""

    id: uuid.UUID
    user_id: uuid.UUID
    key_scope: str
    conversation_id: uuid.UUID | None
    object_key: str
    sha256: bytes
    mime: str
    size: int
    original_name_enc: Sealed | None
    scan_status: str
    scan_engine: str
    parse_status: str
    ocr_text_enc: Sealed | None
    derived_from: uuid.UUID | None
    created_at: datetime
    archive_project_id: uuid.UUID | None = None
    archive_source_id: uuid.UUID | None = None


@dataclass(frozen=True)
class JobRecord:
    """One row of the jobs table (D2)."""

    id: uuid.UUID
    kind: str
    payload_enc: Sealed | None
    state: str
    attempts: int
    run_at: datetime
    locked_by: str | None
    locked_at: datetime | None
    last_error: str | None


class FileStore(Protocol):
    """Every state change is a compare-and-set on the previous values."""

    async def insert_file(self, row: FileRecord) -> None: ...

    async def insert_archive(self, row: FileRecord) -> FileRecord: ...

    async def project_archive(
        self, user_id: uuid.UUID, project_id: uuid.UUID
    ) -> list[FileRecord]: ...

    async def conversation_files(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> list[FileRecord]: ...

    async def stored_bytes(self, user_id: uuid.UUID) -> int: ...

    async def file(self, file_id: uuid.UUID) -> FileRecord | None: ...

    async def owns_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> bool:
        """True for a live conversation of this user."""
        ...

    async def file_of_user(self, user_id: uuid.UUID, file_id: uuid.UUID) -> FileRecord | None: ...

    async def files_of_user(self, user_id: uuid.UUID, limit: int) -> list[FileRecord]:
        """The newest uploads of this user, without derived files and deleted conversations."""
        ...

    async def derived_files(self, file_id: uuid.UUID) -> list[FileRecord]: ...

    async def set_scan(
        self, file_id: uuid.UUID, old: str, new: str, *, engine: str | None = None
    ) -> bool:
        """scan_status compare-and-set; False when the row is not in `old`."""
        ...

    async def set_parse(self, file_id: uuid.UUID, old: str, new: str) -> bool:
        """parse_status compare-and-set; False when the row is not in `old`."""
        ...

    async def set_ocr_text(self, file_id: uuid.UUID, sealed: Sealed) -> bool:
        """Store the redacted OCR text (ocr_text_enc)."""
        ...

    async def promote_object_key(self, file_id: uuid.UUID, old_key: str, new_key: str) -> bool:
        """The row follows its bytes from q/ to c/ and becomes CLEAN in one transaction."""
        ...

    async def delete_file(self, file_id: uuid.UUID) -> bool:
        """Hard delete; the AFTER DELETE trigger enqueues the object bytes."""
        ...

    async def object_keys(self) -> list[str]:
        """Every object key of every live row (vault reconciliation)."""
        ...

    async def purge_queue(self, limit: int) -> list[str]:
        """Object keys whose rows are gone, oldest first."""
        ...

    async def purged(self, object_keys: list[str]) -> None:
        """The bytes of these objects are removed; forget the keys."""
        ...

    async def pending_files(self, older_than: datetime) -> list[FileRecord]:
        """Files with scan or parse PENDING, older than the cutoff (reconciliation)."""
        ...

    async def attached(self, file_id: uuid.UUID) -> bool:
        """True while a message still references the file (attachments)."""
        ...


@dataclass(frozen=True)
class DocumentRecord:
    """One row of the documents table; `status` says which page the next job reads."""

    id: uuid.UUID
    user_id: uuid.UUID
    file_id: uuid.UUID
    title_enc: Sealed | None
    status: str


@dataclass(frozen=True)
class ChunkRecord:
    """One row of doc_chunks; its vector is handled by services/rag."""

    id: uuid.UUID
    document_id: uuid.UUID
    idx: int
    text_enc: Sealed
    #: Position only (page, sheet, lines): the column is not encrypted.
    meta: dict[str, object]


class DocumentStore(Protocol):
    async def document_of_file(self, file_id: uuid.UUID) -> DocumentRecord | None: ...

    async def insert_document(self, row: DocumentRecord) -> None: ...

    async def add_chunks(
        self, document_id: uuid.UUID, rows: Sequence[ChunkRecord], old: str, new: str
    ) -> bool:
        """Insert the chunks of one job and move `status`, together or not at all."""
        ...

    async def chunk_count(self, document_id: uuid.UUID) -> int: ...

    async def chunks_of_file(self, file_id: uuid.UUID, limit: int) -> list[ChunkRecord]:
        """The first chunks of a finished document, in order."""
        ...


class JobSink(Protocol):
    """Where a service leaves its jobs."""

    async def enqueue(
        self, job_id: uuid.UUID, *, kind: str, payload_enc: Sealed, run_at: datetime
    ) -> None:
        """Insert a job. The payload is sealed to `job_id`, so the row must carry that id."""
        ...


class JobBoard(JobSink, Protocol):
    """What a handler may do with the queue."""

    async def queue_depth(self, kinds: tuple[str, ...]) -> int:
        """Runnable jobs of `kinds` (used by the health endpoint and tests)."""
        ...


class JobQueue(JobBoard, Protocol):
    """The jobs table (C2): enqueue for the worker, claim with SKIP LOCKED."""

    async def claim(
        self,
        *,
        kinds: tuple[str, ...],
        worker: str,
        now: datetime,
        stale_after_s: float,
    ) -> JobRecord | None:
        """FOR UPDATE SKIP LOCKED over due jobs of `kinds`; resets stale locks."""
        ...

    async def heartbeat(self, job_id: uuid.UUID, worker: str) -> bool:
        """Refresh locked_at while the job runs (D2: 5 minute lock timeout)."""
        ...

    async def finish(self, job_id: uuid.UUID, *, state: str, attempts: int) -> bool: ...

    async def fail(
        self, job_id: uuid.UUID, *, attempts: int, retry_at: datetime, error: str
    ) -> bool: ...
