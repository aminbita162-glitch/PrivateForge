"""Files of one temporary chat (Phase 13 D7): sealed bytes on a tmpfs, rows in memory."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import structlog

from app.core.clock import Clock
from app.core.crypto.aead import CryptoError
from app.core.crypto.columns import ColumnRef, EncryptedJSON, EncryptedText, JSONValue, Sealed
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.files.service import FileParts, FileService, FileView
from app.services.files.store import (
    CLEAN_PREFIX,
    JOB_PROCESS,
    PARSE_COMPLETED,
    PARSE_ERROR,
    PARSE_PENDING,
    SCAN_CLEAN,
    SCAN_ERROR,
    SCAN_PENDING,
    ChunkRecord,
    DocumentRecord,
    FileRecord,
)
from app.services.files.vault import Vault, VaultError
from app.services.temporary.stores import RamDocumentStore, RamFileStore
from app.services.temporary.worker import FileWorker, Processed

#: All files of one temporary chat together, with their sanitized copies.
MAX_BYTES: Final = 10 * 1024 * 1024
#: The document has every chunk; there is no next page.
READY: Final = "READY"

log = structlog.get_logger("app.temporary")


@dataclass(frozen=True)
class TemporaryFileParts:
    store: RamFileStore
    documents: RamDocumentStore
    worker: FileWorker
    keys: KeyService
    vault: Vault
    clock: Clock
    new_id: Callable[[], uuid.UUID]
    detector: Callable[[bytes], str]


class TemporaryFiles(FileService):
    """FileService whose jobs go to the worker directly."""

    def __init__(self, parts: TemporaryFileParts) -> None:
        super().__init__(
            FileParts(
                store=parts.store,
                queue=_Jobs(self),
                keys=parts.keys,
                vault=parts.vault,
                clock=parts.clock,
                new_id=parts.new_id,
                detector=parts.detector,
            )
        )
        self._rows = parts.store
        self._documents = parts.documents
        self._worker = parts.worker
        self._tasks: set[asyncio.Task[None]] = set()

    def _left(self) -> int:
        return MAX_BYTES - sum(row.size for row in self._rows.rows.values())

    async def upload(
        self,
        *,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID | None,
        original_name: str,
        content: bytes,
    ) -> FileView:
        if len(content) > self._left():
            raise ApiError(413, "TEMPORARY_FILES_FULL")
        return await super().upload(
            user_id=user_id,
            conversation_id=conversation_id,
            original_name=original_name,
            content=content,
        )

    async def close(self) -> None:
        """Nothing writes any more after this."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def take(self, job_id: uuid.UUID, kind: str, payload_enc: Sealed) -> None:
        if kind != JOB_PROCESS:
            # The only other job of FileService removes the bytes of deleted rows.
            keys = await self._rows.purge_queue(len(self._rows.queued_keys))
            for key in keys:
                self._parts.vault.remove(key)
            await self._rows.purged(keys)
            return
        payload = EncryptedJSON.open(
            self._parts.keys,
            table="jobs",
            column="payload_enc",
            row_id=job_id,
            sealed=payload_enc,
        )
        file_id = uuid.UUID(str(payload["file_id"] if isinstance(payload, dict) else payload))
        task = asyncio.create_task(self._process(file_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _process(self, file_id: uuid.UUID) -> None:
        row = self._rows.rows[file_id]
        try:
            content = self._parts.vault.read_bytes(row.id, row.object_key)
            name = self._open_name(row) or ""
            found = await self._worker.process(name, row.mime, content)
            if file_id in self._rows.rows:
                await self._keep(row, found)
        except (
            OSError,
            EOFError,
            TimeoutError,
            ValueError,
            KeyError,
            TypeError,
            VaultError,
            CryptoError,
        ) as exc:
            log.warning("temporary.file_failed", error_type=type(exc).__name__)
            await self._block(row, SCAN_ERROR, PARSE_ERROR)

    async def _block(self, row: FileRecord, scan: str, parse: str) -> None:
        await self._rows.set_scan(row.id, SCAN_PENDING, scan)
        await self._rows.set_parse(row.id, PARSE_PENDING, parse)
        if scan != SCAN_CLEAN:
            self._parts.vault.remove(row.object_key)

    async def _keep(self, row: FileRecord, found: Processed) -> None:
        """Results first, the state last, in the order of the worker (C8)."""
        if found.scan_status != SCAN_CLEAN:
            await self._block(row, found.scan_status, found.parse_status)
            return
        parts, new_id = self._parts, self._parts.new_id
        if row.conversation_id is None:
            raise ValueError
        dek_id = await parts.keys.conversation_dek(row.conversation_id)
        if found.ocr_text is not None:
            ref = ColumnRef("files", "ocr_text_enc", row.id, dek_id)
            sealed = await EncryptedText.seal(parts.keys, ref, found.ocr_text)
            await self._rows.set_ocr_text(row.id, sealed)
        if found.chunks:
            document = DocumentRecord(new_id(), row.user_id, row.id, None, READY)
            await self._documents.insert_document(document)
            chunks = []
            for idx, (text, meta) in enumerate(found.chunks):
                chunk_id = new_id()
                ref = ColumnRef("doc_chunks", "text_enc", chunk_id, dek_id)
                value = await EncryptedText.seal(parts.keys, ref, text)
                chunks.append(ChunkRecord(chunk_id, document.id, idx, value, meta))
            await self._documents.add_chunks(document.id, chunks, READY, READY)
        if found.image and len(found.image) <= self._left():
            await self._derive(row, dek_id, found)
        clean = parts.vault.promote(row.object_key)
        if clean is None:
            raise VaultError("the bytes are gone")
        await self._rows.promote_object_key(row.id, row.object_key, clean)
        parts.vault.remove(row.object_key)
        await self._rows.set_parse(row.id, PARSE_PENDING, found.parse_status)

    async def _derive(self, row: FileRecord, dek_id: int, found: Processed) -> None:
        """The sanitized picture; without it the picture cannot leave this machine."""
        parts, file_id = self._parts, self._parts.new_id()
        key, sha256, size = parts.vault.write(file_id, dek_id, [found.image], prefix=CLEAN_PREFIX)
        ref = ColumnRef("files", "ocr_text_enc", file_id, dek_id)
        counts: dict[str, JSONValue] = dict(found.hidden)
        await self._rows.insert_file(
            FileRecord(
                id=file_id,
                user_id=row.user_id,
                key_scope=row.key_scope,
                conversation_id=row.conversation_id,
                object_key=key,
                sha256=sha256,
                mime="image/png",
                size=size,
                original_name_enc=None,
                scan_status=SCAN_CLEAN,
                scan_engine=found.engine,
                parse_status=PARSE_COMPLETED,
                ocr_text_enc=await EncryptedJSON.seal(parts.keys, ref, {"hidden": counts}),
                derived_from=row.id,
                created_at=parts.clock.now(),
            )
        )


class _Jobs:
    """JobSink of one chat."""

    def __init__(self, files: TemporaryFiles) -> None:
        self._files = files

    async def enqueue(
        self, job_id: uuid.UUID, *, kind: str, payload_enc: Sealed, run_at: datetime
    ) -> None:
        await self._files.take(job_id, kind, payload_enc)
