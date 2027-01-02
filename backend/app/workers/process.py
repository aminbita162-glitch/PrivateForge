"""Handler of file.process (C8): from quarantined bytes to a usable file.

Untrusted bytes are parsed in the sandbox process only. This side decides: malware verdict,
type checks, what has to be hidden, encryption, and the state of the rows. The order of the
writes makes a repeated job safe: results first, parse_status last. A file whose job fails
for good becomes ERROR and stays blocked.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.crypto.columns import ColumnRef, EncryptedJSON, EncryptedText, JSONValue
from app.core.crypto.registry import KeyService
from app.services.files import images, validate
from app.services.files.chunking import MAX_CHUNKS, Chunk, DocumentLimitError, chunk_prose
from app.services.files.scan import Scanner
from app.services.files.store import (
    CLEAN_PREFIX,
    JOB_EMBED,
    JOB_PROCESS,
    PARSE_COMPLETED,
    PARSE_ERROR,
    PARSE_PENDING,
    PARSE_UNRELIABLE,
    SCAN_CLEAN,
    SCAN_ERROR,
    SCAN_INFECTED,
    SCAN_PENDING,
    ChunkRecord,
    DocumentRecord,
    DocumentStore,
    FileRecord,
)
from app.services.files.vault import Vault, VaultUnavailableError
from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.pseudonyms import PseudonymBook
from app.services.privacy.redaction import PrivacyError, Redactor
from app.workers.imagetask import PIXELS, READING, SIZE
from app.workers.metrics import WorkerMetrics
from app.workers.queue import JobContext, RetryableJobError
from app.workers.repotask import REPOSITORY
from app.workers.sandbox import (
    DOCUMENT_LIMIT_S,
    IMAGE_LIMIT_S,
    SandboxResult,
    SandboxSpec,
    check,
    run_sandboxed,
)

DOCUMENT: Final = "document.json"
#: documents.status: "PAGE:<n>" while scanned pages are left, then READY.
READY: Final = "READY"
#: Both OCR engines are needed before an image may leave (ADR-014).
ENGINES_FOR_IMAGES: Final = 2
_MIN_LIMIT_S: Final = 1.0

Sandbox = Callable[[str, Mapping[str, object], SandboxSpec], SandboxResult]

log = structlog.get_logger("worker.files")


def at_page(page: int | str | None) -> str:
    return f"PAGE:{page}"


@dataclass(frozen=True)
class FileProcessor:
    vault: Vault
    documents: DocumentStore
    redactor: Redactor
    scanner: Scanner
    detector: Callable[[bytes], str]
    second_engine: bool = True
    sandbox: Sandbox = run_sandboxed
    #: Parent of the job directories; a tmpfs in the container.
    work_dir: Path | None = None
    metrics: WorkerMetrics | None = None

    async def __call__(self, context: JobContext) -> None:
        file_id = uuid.UUID(str(context.payload["file_id"]))
        asked = context.payload.get("first_page")
        first_page = None if asked is None else int(str(asked))
        try:
            row = await context.files.file(file_id)
            if row is None or row.parse_status != PARSE_PENDING:
                return  # Deleted meanwhile, or finished by an earlier run of this job.
            if row.scan_status not in (SCAN_PENDING, SCAN_CLEAN):
                return
            await self._process(context, row, first_page)
        except (SQLAlchemyError, PrivacyError, ConnectionError, VaultUnavailableError) as exc:
            # The environment, not the file: try again later.
            raise RetryableJobError(type(exc).__name__) from exc
        except Exception:
            await context.files.set_parse(file_id, PARSE_PENDING, PARSE_ERROR)
            await context.files.set_scan(file_id, SCAN_PENDING, SCAN_ERROR)
            failed = await context.files.file(file_id)
            if failed is not None and failed.mime == validate.REPOSITORY_MIME:
                self.vault.remove(failed.object_key)
            raise

    async def _process(self, context: JobContext, row: FileRecord, first_page: int | None) -> None:
        dek_id = await _file_dek(context.keys, row)
        if row.mime == validate.REPOSITORY_MIME:
            known = await self.documents.document_of_file(row.id)
            if known is not None and known.status == READY:
                # An earlier run stored everything; the archive may be gone already.
                await self._imported(context, row, known.id)
                return
        content = await asyncio.to_thread(self.vault.read_bytes, row.id, row.object_key)
        if hashlib.sha256(content).digest() != row.sha256:
            msg = "stored bytes differ from the uploaded ones"
            raise ValueError(msg)
        if row.scan_status == SCAN_PENDING:
            if await asyncio.to_thread(self.scanner.infected, content):
                await self._destroy(context, row)
                return
            if row.mime == validate.REPOSITORY_MIME:
                found = validate.check_repository(content)
            else:
                found = await asyncio.to_thread(
                    validate.check_upload, content, detect=self.detector
                )
            if found.mime != row.mime:
                msg = "type differs from the uploaded one"
                raise ValueError(msg)
        if row.archive_project_id is not None:
            await self._clean(context, row)
            await context.files.set_parse(row.id, PARSE_PENDING, PARSE_COMPLETED)
            return
        with tempfile.TemporaryDirectory(prefix="pf-job-", dir=self.work_dir) as name:
            job = Path(name)
            (job / "input").write_bytes(content)
            del content
            if row.mime in validate.IMAGE_MIMES:
                await self._image(context, row, dek_id, job)
            elif row.mime == validate.REPOSITORY_MIME:
                await self._repository(context, row, dek_id, job)
            else:
                await self._document(context, row, dek_id, job, first_page)

    async def _destroy(self, context: JobContext, row: FileRecord) -> None:
        """INFECTED: the bytes go at once, hash and metadata stay (C8)."""
        await context.files.set_scan(
            row.id, SCAN_PENDING, SCAN_INFECTED, engine=self.scanner.engine
        )
        await context.files.set_parse(row.id, PARSE_PENDING, PARSE_ERROR)
        self.vault.remove(row.object_key)
        log.warning("file.infected", file_id=str(row.id), engine=self.scanner.engine)

    async def _clean(self, context: JobContext, row: FileRecord) -> None:
        """q/ -> c/: verified copy, then the row, then the q/ object (C8 D3)."""
        if row.scan_status == SCAN_CLEAN:
            return
        await context.files.set_scan(row.id, SCAN_PENDING, SCAN_PENDING, engine=self.scanner.engine)
        new_key = await asyncio.to_thread(self.vault.promote, row.object_key)
        if new_key is None or not await context.files.promote_object_key(
            row.id, row.object_key, new_key
        ):
            msg = "promotion lost its row or its bytes"
            raise RuntimeError(msg)
        self.vault.remove(row.object_key)

    async def _run(self, kind: str, payload: dict[str, object], limit_s: float) -> None:
        spec = SandboxSpec(timeout_s=max(limit_s, _MIN_LIMIT_S), cpu_seconds=int(limit_s) + 1)
        check(await asyncio.to_thread(self.sandbox, kind, payload, spec))

    # -- images ----------------------------------------------------------------

    async def _image(self, context: JobContext, row: FileRecord, dek_id: int, job: Path) -> None:
        started = context.clock.monotonic()
        paths: dict[str, object] = {"input": str(job / "input"), "output": str(job)}
        await self._run("image.decode", paths, IMAGE_LIMIT_S)
        size = json.loads((job / SIZE).read_text(encoding="utf-8"))
        width, height = int(size["width"]), int(size["height"])
        await self._clean(context, row)
        # A run that died in between left a sanitized copy without a finished original.
        for old in await context.files.derived_files(row.id):
            await context.files.delete_file(old.id)
        left = IMAGE_LIMIT_S - (context.clock.monotonic() - started)
        request = {**paths, "width": width, "height": height, "second_engine": self.second_engine}
        await self._run("image.ocr", request, left)
        report = json.loads((job / READING).read_text(encoding="utf-8"))
        readings = images.parse_readings(report["readings"])
        assessment = await images.assess(readings, self.redactor.spans)
        if self.metrics is not None:
            self.metrics.picture(readings, reliable=assessment.reliable)
        if not assessment.reliable:
            await context.files.set_parse(row.id, PARSE_PENDING, PARSE_UNRELIABLE)
            return
        text = self._masked(assessment)
        ref = ColumnRef("files", "ocr_text_enc", row.id, dek_id)
        await context.files.set_ocr_text(row.id, await EncryptedText.seal(context.keys, ref, text))
        if len(report["engines"]) >= ENGINES_FOR_IMAGES:
            pixels = (job / PIXELS).read_bytes()
            clean = await asyncio.to_thread(
                images.sanitized_png, pixels, (width, height), assessment.areas
            )
            await self._derive(context, row, dek_id, clean, dict(assessment.counts))
        await context.files.set_parse(row.id, PARSE_PENDING, PARSE_COMPLETED)

    def _masked(self, assessment: images.Assessment) -> str:
        """Secrets are removed before storage; PII gets its placeholders at send time (C7)."""
        secrets = [span for span in assessment.spans if span.span_class == SpanClass.S]
        return self.redactor.replace(assessment.text, secrets, PseudonymBook())

    async def _derive(
        self,
        context: JobContext,
        row: FileRecord,
        dek_id: int,
        content: bytes,
        counts: dict[str, JSONValue],
    ) -> None:
        """The sanitized image is a file of its own; its hash is what an approval names."""
        file_id = context.new_id()
        key, sha256, size = await asyncio.to_thread(
            self.vault.write, file_id, dek_id, [content], prefix=CLEAN_PREFIX
        )
        # What was hidden, for the approval screen: kinds and numbers, never a value.
        ref = ColumnRef("files", "ocr_text_enc", file_id, dek_id)
        report = await EncryptedJSON.seal(context.keys, ref, {"hidden": counts})
        await context.files.insert_file(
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
                scan_engine=self.scanner.engine,
                parse_status=PARSE_COMPLETED,
                ocr_text_enc=report,
                derived_from=row.id,
                created_at=context.clock.now(),
            )
        )

    # -- documents -------------------------------------------------------------

    async def _document(
        self, context: JobContext, row: FileRecord, dek_id: int, job: Path, first_page: int | None
    ) -> None:
        document = await self._row(context, row, dek_id)
        if first_page is None and document.status != READY:
            # A job without a page (upload or reconciliation) goes on where the last one ended.
            first_page = int(document.status.removeprefix(at_page("")))
        if document.status != READY and document.status != at_page(first_page):
            return  # A repeated job; the page it asks for is stored already.
        if document.status != READY:
            request: dict[str, object] = {
                "input": str(job / "input"),
                "output": str(job),
                "mime": row.mime,
                "suffix": _suffix(context.keys, row),
                "first_page": first_page,
            }
            await self._run("document", request, DOCUMENT_LIMIT_S)
            report = json.loads((job / DOCUMENT).read_text(encoding="utf-8"))
            await self._clean(context, row)
            chunks = await self._chunks(report)
            page = report["next_page"]
            following = READY if page is None else at_page(int(page))
            start = await self.documents.chunk_count(document.id)
            if start + len(chunks) > MAX_CHUNKS:
                raise DocumentLimitError
            rows = [
                await _sealed_chunk(context, document.id, dek_id, start + number, chunk)
                for number, chunk in enumerate(chunks)
            ]
            await self.documents.add_chunks(document.id, rows, document.status, following)
            if page is not None:
                payload: dict[str, JSONValue] = {"file_id": str(row.id), "first_page": int(page)}
                await context.jobs.send(JOB_PROCESS, payload)
                return
        await context.jobs.send(JOB_EMBED, {"document_id": str(document.id)})
        await context.files.set_parse(row.id, PARSE_PENDING, PARSE_COMPLETED)

    # -- repositories ----------------------------------------------------------

    async def _repository(
        self, context: JobContext, row: FileRecord, dek_id: int, job: Path
    ) -> None:
        """Code chunks instead of the archive, which may hold files that must not be kept."""
        document = await self._row(context, row, dek_id)
        request: dict[str, object] = {"input": str(job / "input"), "output": str(job)}
        await self._run("repository", request, DOCUMENT_LIMIT_S)
        found = json.loads((job / REPOSITORY).read_text(encoding="utf-8"))
        refused = found["refused"]
        report = {"refused": refused} if refused is not None else found["report"]
        ref = ColumnRef("files", "ocr_text_enc", row.id, dek_id)
        sealed = await EncryptedJSON.seal(context.keys, ref, report)
        await context.files.set_ocr_text(row.id, sealed)
        if refused is not None:
            await context.files.set_scan(row.id, SCAN_PENDING, SCAN_ERROR)
            await context.files.set_parse(row.id, PARSE_PENDING, PARSE_ERROR)
            self.vault.remove(row.object_key)
            log.warning("repository.refused", file_id=str(row.id), reason=refused)
            return
        rows = []
        for number, item in enumerate(found["chunks"]):
            masked = await self.redactor.mask_secrets(str(item["text"]))
            chunk = Chunk(masked.text, dict(item["meta"]))
            rows.append(await _sealed_chunk(context, document.id, dek_id, number, chunk))
        await self.documents.add_chunks(document.id, rows, document.status, READY)
        await self._imported(context, row, document.id)

    async def _imported(self, context: JobContext, row: FileRecord, document_id: uuid.UUID) -> None:
        self.vault.remove(row.object_key)
        await context.jobs.send(JOB_EMBED, {"document_id": str(document_id)})
        await context.files.set_scan(row.id, SCAN_PENDING, SCAN_CLEAN)
        await context.files.set_parse(row.id, PARSE_PENDING, PARSE_COMPLETED)

    async def _row(self, context: JobContext, row: FileRecord, dek_id: int) -> DocumentRecord:
        known = await self.documents.document_of_file(row.id)
        if known is not None:
            return known
        document_id = context.new_id()
        title = _original_name(context.keys, row)
        ref = ColumnRef("documents", "title_enc", document_id, dek_id)
        document = DocumentRecord(
            id=document_id,
            user_id=row.user_id,
            file_id=row.id,
            title_enc=await EncryptedText.seal(context.keys, ref, title) if title else None,
            status=at_page(0),
        )
        await self.documents.insert_document(document)
        return document

    async def _chunks(self, report: dict[str, object]) -> list[Chunk]:
        """Mask every chunk; scanned pages are masked as a whole and cut afterwards."""
        found, scans = report["chunks"], report["scans"]
        if not isinstance(found, list) or not isinstance(scans, dict):
            raise TypeError
        chunks: list[Chunk] = []
        for item in found:
            masked = await self.redactor.mask_secrets(str(item["text"]))
            chunks.append(Chunk(masked.text, dict(item["meta"])))
        for page, rows in scans.items():
            assessment = await images.assess(images.parse_readings(rows), self.redactor.spans)
            meta: dict[str, object] = {"page": int(page), "ocr": True}
            chunks += chunk_prose(self._masked(assessment), meta)
        if scans:
            chunks.sort(key=lambda chunk: int(str(chunk.meta.get("page", 0))))
        return chunks


async def _file_dek(keys: KeyService, row: FileRecord) -> int:
    """The DEK of the file's scope; a missing conversation key is never created here."""
    if row.conversation_id is None:
        return keys.active_global()
    dek_id = await keys.load_conversation(row.conversation_id)
    if dek_id is None:
        msg = "the conversation of the file has no key"
        raise ValueError(msg)
    return dek_id


def _original_name(keys: KeyService, row: FileRecord) -> str:
    if row.original_name_enc is None:
        return ""
    return EncryptedText.open(
        keys,
        table="files",
        column="original_name_enc",
        row_id=row.id,
        sealed=row.original_name_enc,
    )


def _suffix(keys: KeyService, row: FileRecord) -> str:
    """Only a hint for the chunker; the type was decided from the content."""
    return PurePosixPath(_original_name(keys, row)).suffix.lower()[:8]


async def _sealed_chunk(
    context: JobContext, document_id: uuid.UUID, dek_id: int, idx: int, chunk: Chunk
) -> ChunkRecord:
    chunk_id = context.new_id()
    ref = ColumnRef("doc_chunks", "text_enc", chunk_id, dek_id)
    sealed = await EncryptedText.seal(context.keys, ref, chunk.text)
    return ChunkRecord(chunk_id, document_id, idx, sealed, chunk.meta)
