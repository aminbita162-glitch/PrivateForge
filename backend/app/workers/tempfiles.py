"""Worker side of the files of temporary chats (Phase 13 D7).

Every file gets the same treatment as a file from the queue, by the same code, but with rows in
memory, throwaway keys and a directory on the tmpfs of the worker that is removed afterwards.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

import structlog

from app.core.clock import Clock
from app.core.crypto.columns import ColumnRef, EncryptedJSON, EncryptedText, JSONValue, Sealed
from app.core.crypto.registry import KeyService
from app.services.files.chunking import MAX_CHUNKS
from app.services.files.store import (
    JOB_PROCESS,
    PARSE_PENDING,
    SCAN_PENDING,
    SCOPE_USER_GLOBAL,
    DocumentStore,
    FileRecord,
)
from app.services.files.vault import Vault
from app.services.temporary.files import MAX_BYTES
from app.services.temporary.stores import RamDocumentStore, RamFileStore, throwaway_keys
from app.services.temporary.worker import Processed
from app.workers.queue import Handler, JobContext

_REQUEST_S: Final = 30.0

log = structlog.get_logger("worker.temporary")


class _Pages:
    """The queue of one file; only the next page of a scanned document is of interest."""

    def __init__(self) -> None:
        self.waiting: list[tuple[uuid.UUID, Sealed]] = []

    async def enqueue(
        self, job_id: uuid.UUID, *, kind: str, payload_enc: Sealed, run_at: datetime
    ) -> None:
        if kind == JOB_PROCESS:
            self.waiting.append((job_id, payload_enc))

    async def queue_depth(self, kinds: tuple[str, ...]) -> int:
        return len(self.waiting) if JOB_PROCESS in kinds else 0


@dataclass(frozen=True)
class _File:
    name: str = field(repr=False)
    mime: str
    content: bytes = field(repr=False)


class FileServer:
    """Answers app.services.temporary.worker."""

    def __init__(
        self,
        path: Path,
        handler: Callable[[Vault, DocumentStore], Handler],
        clock: Clock,
        new_id: Callable[[], uuid.UUID],
    ) -> None:
        self._path = path
        self._handler = handler
        self._clock = clock
        self._new_id = new_id
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._path.unlink(missing_ok=True)
        self._server = await asyncio.start_unix_server(self._answer, self._path)
        self._path.chmod(0o660)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            self._path.unlink(missing_ok=True)

    async def _answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        rows = RamFileStore()
        # The chat ended or the file was deleted: without its row the work does not start.
        gone: asyncio.Task[None] | None = None
        try:
            async with asyncio.timeout(_REQUEST_S):
                head = json.loads(await reader.readline())
                size = int(head["size"])
                if not 0 < size <= MAX_BYTES:
                    raise ValueError
                file = _File(str(head["name"]), str(head["mime"]), await reader.readexactly(size))
            gone = asyncio.create_task(_forget(reader, rows))
            writer.write((await self._process(file, rows)).dump())
            await writer.drain()
        except (OSError, EOFError, ValueError, KeyError, TypeError, TimeoutError) as exc:
            log.warning("temporary.refused", error_type=type(exc).__name__)
        finally:
            if gone is not None:
                gone.cancel()
            writer.close()

    async def _process(self, file: _File, rows: RamFileStore) -> Processed:
        keys = await throwaway_keys()
        try:
            with tempfile.TemporaryDirectory(prefix="pf-temporary-") as directory:
                vault, documents = Vault(Path(directory), keys), RamDocumentStore()
                row = await self._row(file, keys, vault)
                await rows.insert_file(row)
                work = self._run(row.id, rows, keys, self._handler(vault, documents))
                # A file can fail in every way that a parser can; it stays blocked then.
                [error] = await asyncio.gather(work, return_exceptions=True)
                if isinstance(error, Exception):
                    log.warning("temporary.failed", error_type=type(error).__name__)
                done = rows.rows.get(row.id)
                if done is None or isinstance(error, BaseException):
                    return Processed()
                return await _result(done, rows, documents, _Opener(keys, vault))
        finally:
            keys.lock()

    async def _run(
        self, file_id: uuid.UUID, rows: RamFileStore, keys: KeyService, handler: Handler
    ) -> None:
        """The jobs of the file one after the other, until no page is left."""
        pages = _Pages()
        payload: dict[str, JSONValue] = {"file_id": str(file_id)}
        while True:
            context = JobContext(
                job_id=self._new_id(),
                payload=payload,
                files=rows,
                queue=pages,
                keys=keys,
                clock=self._clock,
                new_id=self._new_id,
            )
            await handler(context)
            if not pages.waiting:
                return
            job_id, sealed = pages.waiting.pop(0)
            opened = EncryptedJSON.open(
                keys, table="jobs", column="payload_enc", row_id=job_id, sealed=sealed
            )
            if not isinstance(opened, dict):
                raise TypeError
            payload = opened

    async def _row(self, file: _File, keys: KeyService, vault: Vault) -> FileRecord:
        file_id, dek_id = self._new_id(), keys.active_global()
        object_key, sha256, size = vault.write(file_id, dek_id, [file.content])
        name = ColumnRef("files", "original_name_enc", file_id, dek_id)
        return FileRecord(
            id=file_id,
            user_id=file_id,
            key_scope=SCOPE_USER_GLOBAL,
            conversation_id=None,
            object_key=object_key,
            sha256=sha256,
            mime=file.mime,
            size=size,
            original_name_enc=await EncryptedText.seal(keys, name, file.name),
            scan_status=SCAN_PENDING,
            scan_engine="sandbox-only",
            parse_status=PARSE_PENDING,
            ocr_text_enc=None,
            derived_from=None,
            created_at=self._clock.now(),
        )


async def _forget(reader: asyncio.StreamReader, rows: RamFileStore) -> None:
    """The backend sends nothing after the file, so the next event is the end."""
    await reader.read(1)
    rows.rows.clear()


@dataclass(frozen=True)
class _Opener:
    keys: KeyService
    vault: Vault

    def text(self, table: str, column: str, row_id: uuid.UUID, sealed: Sealed) -> str:
        return EncryptedText.open(
            self.keys, table=table, column=column, row_id=row_id, sealed=sealed
        )

    def hidden(self, row: FileRecord) -> dict[str, int]:
        if row.ocr_text_enc is None:
            return {}
        report = EncryptedJSON.open(
            self.keys, table="files", column="ocr_text_enc", row_id=row.id, sealed=row.ocr_text_enc
        )
        counts = report.get("hidden") if isinstance(report, dict) else None
        found = counts.items() if isinstance(counts, dict) else ()
        return {kind: number for kind, number in found if isinstance(number, int)}


async def _result(
    row: FileRecord, rows: RamFileStore, documents: RamDocumentStore, opener: _Opener
) -> Processed:
    text = row.ocr_text_enc
    chunks = await documents.chunks_of_file(row.id, MAX_CHUNKS)
    derived = await rows.derived_files(row.id)
    return Processed(
        scan_status=row.scan_status,
        parse_status=row.parse_status,
        engine=row.scan_engine,
        ocr_text=None if text is None else opener.text("files", "ocr_text_enc", row.id, text),
        chunks=[
            (opener.text("doc_chunks", "text_enc", chunk.id, chunk.text_enc), chunk.meta)
            for chunk in chunks
        ],
        hidden=opener.hidden(derived[0]) if derived else {},
        image=opener.vault.read_bytes(derived[0].id, derived[0].object_key) if derived else b"",
    )
