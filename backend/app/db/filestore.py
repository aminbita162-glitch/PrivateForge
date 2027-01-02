"""FileStore and JobQueue on PostgreSQL (C2 files/jobs, Phase 12 D1/D2).

Core queries with bound parameters only (R-065); every state change is a
compare-and-set so two workers cannot process the same file twice.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import RowMapping, Select, delete, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.crypto.columns import Sealed
from app.db.models import metadata
from app.services.files.store import (
    JOB_DONE,
    JOB_QUEUED,
    JOB_RUNNING,
    PARSE_PENDING,
    SCAN_CLEAN,
    SCAN_PENDING,
    ChunkRecord,
    DocumentRecord,
    FileRecord,
    JobRecord,
)

_FILES: Final = metadata.tables["files"]
_CONVERSATIONS: Final = metadata.tables["conversations"]
_ATTACHMENTS: Final = metadata.tables["attachments"]
_PURGE: Final = metadata.tables["object_purge_queue"]
_DOCUMENTS: Final = metadata.tables["documents"]
_CHUNKS: Final = metadata.tables["doc_chunks"]
_JOBS: Final = metadata.tables["jobs"]
_DERIVED: Final = metadata.tables["files"].alias("derived")

_FILE_COLUMNS: Final = (
    "id",
    "user_id",
    "key_scope",
    "conversation_id",
    "object_key",
    "sha256",
    "mime",
    "size",
    "original_name_enc",
    "scan_status",
    "scan_engine",
    "parse_status",
    "ocr_text_enc",
    "derived_from",
    "created_at",
    "archive_project_id",
    "archive_source_id",
)

_JOB_COLUMNS: Final = (
    "id",
    "kind",
    "payload_enc",
    "state",
    "attempts",
    "run_at",
    "locked_by",
    "locked_at",
    "last_error",
)


def _fields(record: type[DocumentRecord | ChunkRecord]) -> tuple[str, ...]:
    return tuple(record.__dataclass_fields__)


def _file_record(row: RowMapping) -> FileRecord:
    return FileRecord(**{name: row[name] for name in _FILE_COLUMNS})


def _job_record(row: RowMapping) -> JobRecord:
    return JobRecord(**{name: row[name] for name in _JOB_COLUMNS})


class SqlFileStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def insert_file(self, row: FileRecord) -> None:
        values = {name: getattr(row, name) for name in _FILE_COLUMNS}
        async with self._engine.begin() as conn:
            await conn.execute(insert(_FILES).values(values))

    async def insert_archive(self, row: FileRecord) -> FileRecord:
        values = {name: getattr(row, name) for name in _FILE_COLUMNS}
        insert_row = pg_insert(_FILES).values(values)
        query = insert_row.on_conflict_do_update(
            constraint="uq_files_archive_source",
            set_={"archive_source_id": insert_row.excluded.archive_source_id},
        ).returning(*(_FILES.c[name] for name in _FILE_COLUMNS))
        async with self._engine.begin() as conn:
            return _file_record((await conn.execute(query)).mappings().one())

    async def project_archive(self, user_id: uuid.UUID, project_id: uuid.UUID) -> list[FileRecord]:
        query = self._originals(user_id).where(_FILES.c.archive_project_id == project_id)
        async with self._engine.connect() as conn:
            return [_file_record(row) for row in (await conn.execute(query)).mappings()]

    async def conversation_files(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> list[FileRecord]:
        query = self._originals(user_id).where(_FILES.c.conversation_id == conversation_id)
        async with self._engine.connect() as conn:
            return [_file_record(row) for row in (await conn.execute(query)).mappings()]

    async def stored_bytes(self, user_id: uuid.UUID) -> int:
        query = select(func.coalesce(func.sum(_FILES.c.size), 0)).where(
            _FILES.c.user_id == user_id, _FILES.c.scan_status == SCAN_CLEAN
        )
        async with self._engine.connect() as conn:
            return int((await conn.execute(query)).scalar_one())

    async def file(self, file_id: uuid.UUID) -> FileRecord | None:
        query = select(*(_FILES.c[name] for name in _FILE_COLUMNS)).where(_FILES.c.id == file_id)
        async with self._engine.connect() as conn:
            row = (await conn.execute(query)).mappings().first()
        return _file_record(row) if row is not None else None

    async def owns_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> bool:
        query = select(_CONVERSATIONS.c.id).where(
            _CONVERSATIONS.c.id == conversation_id,
            _CONVERSATIONS.c.user_id == user_id,
            _CONVERSATIONS.c.deleted_at.is_(None),
        )
        async with self._engine.connect() as conn:
            return (await conn.execute(query)).first() is not None

    async def file_of_user(self, user_id: uuid.UUID, file_id: uuid.UUID) -> FileRecord | None:
        query = select(*(_FILES.c[name] for name in _FILE_COLUMNS)).where(
            _FILES.c.id == file_id, _FILES.c.user_id == user_id
        )
        async with self._engine.connect() as conn:
            row = (await conn.execute(query)).mappings().first()
        return _file_record(row) if row is not None else None

    def _originals(self, user_id: uuid.UUID) -> Select[Any]:
        return (
            select(*(_FILES.c[name] for name in _FILE_COLUMNS))
            .where(_FILES.c.user_id == user_id, _FILES.c.derived_from.is_(None))
            .order_by(_FILES.c.created_at.desc(), _FILES.c.id.desc())
        )

    async def files_of_user(self, user_id: uuid.UUID, limit: int) -> list[FileRecord]:
        query = (
            self._originals(user_id)
            .outerjoin(_CONVERSATIONS, _CONVERSATIONS.c.id == _FILES.c.conversation_id)
            .where(
                _FILES.c.archive_project_id.is_(None),
                _CONVERSATIONS.c.deleted_at.is_(None),
            )
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).mappings().all()
        return [_file_record(row) for row in rows]

    async def derived_files(self, file_id: uuid.UUID) -> list[FileRecord]:
        query = select(*(_DERIVED.c[name] for name in _FILE_COLUMNS)).where(
            _DERIVED.c.derived_from == file_id
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).mappings().all()
        return [_file_record(row) for row in rows]

    async def set_scan(
        self, file_id: uuid.UUID, old: str, new: str, *, engine: str | None = None
    ) -> bool:
        values: dict[str, object] = {"scan_status": new}
        if engine is not None:
            values["scan_engine"] = engine
        query = (
            update(_FILES)
            .where(_FILES.c.id == file_id, _FILES.c.scan_status == old)
            .values(**values)
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def set_parse(self, file_id: uuid.UUID, old: str, new: str) -> bool:
        query = (
            update(_FILES)
            .where(_FILES.c.id == file_id, _FILES.c.parse_status == old)
            .values(parse_status=new)
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def set_ocr_text(self, file_id: uuid.UUID, sealed: Sealed) -> bool:
        query = update(_FILES).where(_FILES.c.id == file_id).values(ocr_text_enc=sealed)
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def promote_object_key(self, file_id: uuid.UUID, old_key: str, new_key: str) -> bool:
        """The q/ -> c/ rename and the CLEAN transition in one transaction."""
        query = (
            update(_FILES)
            .where(
                _FILES.c.id == file_id,
                _FILES.c.object_key == old_key,
                _FILES.c.scan_status == SCAN_PENDING,
            )
            .values(object_key=new_key, scan_status="CLEAN")
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def delete_file(self, file_id: uuid.UUID) -> bool:
        async with self._engine.begin() as conn:
            return (await conn.execute(delete(_FILES).where(_FILES.c.id == file_id))).rowcount == 1

    async def object_keys(self) -> list[str]:
        query = select(_FILES.c.object_key)
        async with self._engine.connect() as conn:
            return [str(key) for key in (await conn.execute(query)).scalars()]

    async def purge_queue(self, limit: int) -> list[str]:
        query = select(_PURGE.c.object_key).order_by(_PURGE.c.enqueued_at).limit(limit)
        async with self._engine.connect() as conn:
            return [str(key) for key in (await conn.execute(query)).scalars()]

    async def purged(self, object_keys: list[str]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(delete(_PURGE).where(_PURGE.c.object_key.in_(object_keys)))

    async def attached(self, file_id: uuid.UUID) -> bool:
        query = (
            select(func.count()).select_from(_ATTACHMENTS).where(_ATTACHMENTS.c.file_id == file_id)
        )
        async with self._engine.connect() as conn:
            return int((await conn.execute(query)).scalar_one()) > 0

    async def pending_files(self, older_than: datetime) -> list[FileRecord]:
        """Files whose processing never finished, before or after the promotion."""
        query = select(*(_FILES.c[name] for name in _FILE_COLUMNS)).where(
            or_(_FILES.c.scan_status == SCAN_PENDING, _FILES.c.parse_status == PARSE_PENDING),
            _FILES.c.created_at < older_than,
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).mappings().all()
        return [_file_record(row) for row in rows]


class SqlDocumentStore:
    """documents and doc_chunks (C8, Phase 12 D6)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def document_of_file(self, file_id: uuid.UUID) -> DocumentRecord | None:
        query = select(*(_DOCUMENTS.c[name] for name in _fields(DocumentRecord))).where(
            _DOCUMENTS.c.file_id == file_id
        )
        async with self._engine.connect() as conn:
            row = (await conn.execute(query)).mappings().first()
        return DocumentRecord(**row) if row is not None else None

    async def insert_document(self, row: DocumentRecord) -> None:
        values = {name: getattr(row, name) for name in _fields(DocumentRecord)}
        async with self._engine.begin() as conn:
            await conn.execute(insert(_DOCUMENTS).values(values))

    async def add_chunks(
        self, document_id: uuid.UUID, rows: Sequence[ChunkRecord], old: str, new: str
    ) -> bool:
        moved = (
            update(_DOCUMENTS)
            .where(_DOCUMENTS.c.id == document_id, _DOCUMENTS.c.status == old)
            .values(status=new)
        )
        async with self._engine.begin() as conn:
            if (await conn.execute(moved)).rowcount != 1:
                return False
            if rows:
                names = _fields(ChunkRecord)
                await conn.execute(
                    insert(_CHUNKS), [{name: getattr(row, name) for name in names} for row in rows]
                )
        return True

    async def chunk_count(self, document_id: uuid.UUID) -> int:
        query = (
            select(func.count()).select_from(_CHUNKS).where(_CHUNKS.c.document_id == document_id)
        )
        async with self._engine.connect() as conn:
            return int((await conn.execute(query)).scalar_one())

    async def chunks_of_file(self, file_id: uuid.UUID, limit: int) -> list[ChunkRecord]:
        query = (
            select(*(_CHUNKS.c[name] for name in _fields(ChunkRecord)))
            .join(_DOCUMENTS, _DOCUMENTS.c.id == _CHUNKS.c.document_id)
            .where(_DOCUMENTS.c.file_id == file_id)
            .order_by(_CHUNKS.c.idx)
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return [ChunkRecord(**row) for row in (await conn.execute(query)).mappings()]


class SqlJobQueue:
    """jobs table access for both sides: backend enqueue, worker claim."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def enqueue(
        self, job_id: uuid.UUID, *, kind: str, payload_enc: Sealed, run_at: datetime
    ) -> None:
        values = {
            "id": job_id,
            "kind": kind,
            "payload_enc": payload_enc,
            "state": JOB_QUEUED,
            "run_at": run_at,
        }
        async with self._engine.begin() as conn:
            await conn.execute(insert(_JOBS).values(values))

    async def claim(
        self,
        *,
        kinds: tuple[str, ...],
        worker: str,
        now: datetime,
        stale_after_s: float,
    ) -> JobRecord | None:
        """FOR UPDATE SKIP LOCKED (C2): one job per worker, stale locks reset."""
        stale = now - timedelta(seconds=stale_after_s)
        runnable = or_(
            (_JOBS.c.state == JOB_QUEUED) & (_JOBS.c.run_at <= now),
            (_JOBS.c.state == JOB_RUNNING) & (_JOBS.c.locked_at < stale),
        )
        pick = (
            select(_JOBS.c.id)
            .where(_JOBS.c.kind.in_(kinds), runnable)
            .order_by(_JOBS.c.run_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        query = (
            update(_JOBS)
            .where(_JOBS.c.id == pick)
            .values(
                state=JOB_RUNNING,
                locked_by=worker,
                locked_at=now,
                attempts=_JOBS.c.attempts + 1,
            )
            .returning(*(_JOBS.c[name] for name in _JOB_COLUMNS))
        )
        async with self._engine.begin() as conn:
            row = (await conn.execute(query)).mappings().first()
        return _job_record(row) if row is not None else None

    async def heartbeat(self, job_id: uuid.UUID, worker: str) -> bool:
        query = (
            update(_JOBS)
            .where(
                _JOBS.c.id == job_id,
                _JOBS.c.state == JOB_RUNNING,
                _JOBS.c.locked_by == worker,
            )
            .values(locked_at=func.now())
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def finish(self, job_id: uuid.UUID, *, state: str, attempts: int) -> bool:
        query = (
            update(_JOBS)
            .where(_JOBS.c.id == job_id)
            .values(
                state=state,
                attempts=attempts,
                locked_by=None,
                locked_at=None,
                last_error=None if state == JOB_DONE else _JOBS.c.last_error,
            )
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def fail(
        self, job_id: uuid.UUID, *, attempts: int, retry_at: datetime, error: str
    ) -> bool:
        query = (
            update(_JOBS)
            .where(_JOBS.c.id == job_id)
            .values(
                state=JOB_QUEUED,
                attempts=attempts,
                run_at=retry_at,
                locked_by=None,
                locked_at=None,
                last_error=error[:500],
            )
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def states(self) -> dict[str, int]:
        """Number of jobs by state (metrics)."""
        query = select(_JOBS.c.state, func.count()).group_by(_JOBS.c.state)
        async with self._engine.connect() as conn:
            return {str(state): int(count) for state, count in await conn.execute(query)}

    async def queue_depth(self, kinds: tuple[str, ...]) -> int:
        query = (
            select(func.count())
            .select_from(_JOBS)
            .where(_JOBS.c.kind.in_(kinds), _JOBS.c.state.in_((JOB_QUEUED, JOB_RUNNING)))
        )
        async with self._engine.connect() as conn:
            return int((await conn.execute(query)).scalar_one())
