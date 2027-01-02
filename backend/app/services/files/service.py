"""FileService (C8 D1): upload, signed download and delete.

Upload refuses fail-closed at every step: allowlist on the true type, caps,
image and container guards, then the encrypted write into the quarantine half
of the vault and the processing job for the worker. The row exists before the
job (parents first); a crash between the two is healed by the reconciliation
job, which re-enqueues stuck PENDING files.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from app.core.clock import Clock
from app.core.crypto.columns import (
    ColumnRef,
    EncryptedText,
)
from app.core.crypto.registry import KIND_DEK_GLOBAL, KeyService
from app.core.errors import ApiError
from app.services.files import validate
from app.services.files.jobs import JobSender
from app.services.files.signing import UrlSigner
from app.services.files.store import (
    CLEAN_PREFIX,
    JOB_PROCESS,
    JOB_PURGE,
    PARSE_PENDING,
    SCAN_CLEAN,
    SCAN_PENDING,
    SCOPE_CONVERSATION,
    SCOPE_USER_GLOBAL,
    FileRecord,
    FileStore,
    JobSink,
)
from app.services.files.vault import Vault, VaultFullError, VaultUnavailableError

#: A file that a message still references cannot be deleted (C2 attachments FK).
FILE_IN_USE: Final = "FILE_IN_USE"
#: Newest uploads that the gallery shows.
GALLERY_LIMIT: Final = 100


@dataclass(frozen=True)
class FileView:
    """The API answer for one file; no sealed values leave the service."""

    id: uuid.UUID
    mime: str
    size: int
    scan_status: str
    parse_status: str
    original_name: str | None
    created_at: datetime
    archive_source_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Checked:
    """Bytes and what the validation found out about them."""

    content: bytes = field(repr=False)
    check: validate.UploadCheck
    #: Only an import sets it, because messages refer to the file already.
    file_id: uuid.UUID | None = None
    #: Project and source (file or message) of a copy for the archive of a project.
    archive: tuple[uuid.UUID, uuid.UUID] | None = None


@dataclass(frozen=True)
class FileParts:
    """Collaborators of the service (all injectable for tests)."""

    store: FileStore
    queue: JobSink
    keys: KeyService
    vault: Vault
    clock: Clock
    new_id: Callable[[], uuid.UUID]
    #: True type detection (C8: libmagic); tests inject their own.
    detector: Callable[[bytes], str]


class FileService:
    def __init__(self, parts: FileParts) -> None:
        self._parts = parts
        self._signer = UrlSigner(parts.keys, parts.clock)
        self._jobs = JobSender(parts.queue, parts.keys, parts.clock, parts.new_id)

    def view(self, record: FileRecord) -> FileView:
        return FileView(
            id=record.id,
            mime=record.mime,
            size=record.size,
            scan_status=record.scan_status,
            parse_status=record.parse_status,
            original_name=self._open_name(record),
            created_at=record.created_at,
            archive_source_id=record.archive_source_id,
        )

    def _open_name(self, record: FileRecord) -> str | None:
        sealed = record.original_name_enc
        if sealed is None:
            return None
        return EncryptedText.open(
            self._parts.keys,
            table="files",
            column="original_name_enc",
            row_id=record.id,
            sealed=sealed,
        )

    # -- upload --------------------------------------------------------

    async def upload(
        self,
        *,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID | None,
        original_name: str,
        content: bytes,
    ) -> FileView:
        """Validate, quarantine and enqueue; the answer is the PENDING file."""
        check = self.check(content)
        return await self.store(user_id, conversation_id, original_name, Checked(content, check))

    def check(self, content: bytes) -> validate.UploadCheck:
        return validate.check_upload(content, detect=self._parts.detector)

    async def store(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID | None,
        original_name: str,
        upload: Checked,
        stored: Callable[[FileRecord], Awaitable[None]] | None = None,
    ) -> FileView:
        """Quarantine and enqueue; `stored` adds rows for the file before the job starts."""
        parts, check, archive = self._parts, upload.check, upload.archive
        if conversation_id is not None:
            if not await parts.store.owns_conversation(user_id, conversation_id):
                raise ApiError(404, "NOT_FOUND")
            scope = SCOPE_CONVERSATION
            dek_id = await parts.keys.conversation_dek(conversation_id)
        else:
            scope = SCOPE_USER_GLOBAL
            dek_id = parts.keys.active_global(KIND_DEK_GLOBAL)
        file_id = upload.file_id or parts.new_id()
        try:
            object_key, sha256, size = parts.vault.write(file_id, dek_id, [upload.content])
        except VaultFullError:
            raise ApiError(507, "INSUFFICIENT_STORAGE") from None
        except VaultUnavailableError:
            raise ApiError(503, "SERVICE_UNAVAILABLE") from None
        sealed_name = await EncryptedText.seal(
            parts.keys,
            ColumnRef("files", "original_name_enc", file_id, dek_id),
            original_name,
        )
        record = FileRecord(
            id=file_id,
            user_id=user_id,
            key_scope=scope,
            conversation_id=conversation_id,
            object_key=object_key,
            sha256=sha256,
            mime=check.mime,
            size=size,
            original_name_enc=sealed_name,
            scan_status=SCAN_PENDING,
            scan_engine="sandbox-only",
            parse_status=PARSE_PENDING,
            ocr_text_enc=None,
            derived_from=None,
            created_at=parts.clock.now(),
            archive_project_id=None if archive is None else archive[0],
            archive_source_id=None if archive is None else archive[1],
        )
        if archive is None:
            await parts.store.insert_file(record)
        else:
            saved = await parts.store.insert_archive(record)
            if saved.id != record.id:
                parts.vault.remove(object_key)
                return self.view(saved)
        if stored is not None:
            await stored(record)
        await self._jobs.send(JOB_PROCESS, {"file_id": str(file_id)})
        return self.view(record)

    async def status(self, user_id: uuid.UUID, file_id: uuid.UUID) -> FileView:
        """Where the file is in the pipeline (status chips of the UI)."""
        record = await self._owned(user_id, file_id)
        await self._load_key(record)
        return self.view(record)

    async def uploads(self, user_id: uuid.UUID) -> list[FileView]:
        """The newest files of this user (gallery)."""
        records = await self._parts.store.files_of_user(user_id, GALLERY_LIMIT)
        for record in records:
            await self._load_key(record)
        return [self.view(record) for record in records]

    async def project_archive(self, user_id: uuid.UUID, project_id: uuid.UUID) -> list[FileView]:
        return [
            self.view(row) for row in await self._parts.store.project_archive(user_id, project_id)
        ]

    async def conversation_files(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> list[FileView]:
        if not await self._parts.store.owns_conversation(user_id, conversation_id):
            raise ApiError(404, "NOT_FOUND")
        rows = await self._parts.store.conversation_files(user_id, conversation_id)
        if rows:
            await self._load_key(rows[0])
        return [self.view(row) for row in rows]

    async def stored_bytes(self, user_id: uuid.UUID) -> int:
        return await self._parts.store.stored_bytes(user_id)

    async def copy_to_archive(
        self,
        user_id: uuid.UUID,
        project_id: uuid.UUID,
        conversation_id: uuid.UUID,
        file_id: uuid.UUID,
    ) -> FileView:
        row = await self._owned(user_id, file_id)
        if row.conversation_id != conversation_id:
            raise ApiError(404, "NOT_FOUND")
        if row.scan_status != SCAN_CLEAN or not row.object_key.startswith(CLEAN_PREFIX):
            raise ApiError(409, "FILE_NOT_READY")
        await self._load_key(row)
        data = self._parts.vault.read_bytes(row.id, row.object_key)
        return await self.save_archive(
            user_id, project_id, file_id, self._open_name(row) or str(file_id), data
        )

    async def save_archive(
        self,
        user_id: uuid.UUID,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        name: str,
        data: bytes,
    ) -> FileView:
        upload = Checked(data, self.check(data), archive=(project_id, source_id))
        return await self.store(user_id, None, name, upload)

    # -- download ------------------------------------------------------

    async def download_url(self, user_id: uuid.UUID, file_id: uuid.UUID) -> str:
        """A single-use signed URL, only for CLEAN files that live in c/."""
        record = await self._owned(user_id, file_id)
        if record.scan_status != SCAN_CLEAN or not record.object_key.startswith(CLEAN_PREFIX):
            raise ApiError(409, "FILE_NOT_READY")
        return self._signer.sign(record.id)

    async def open_download(
        self, user_id: uuid.UUID, file_id: uuid.UUID, *, exp: int, token: str
    ) -> tuple[FileRecord, Iterator[bytes]]:
        """Verify the signed URL and return the plaintext stream (C8)."""
        if not self._signer.verify(file_id, exp, token):
            raise ApiError(403, "URL_SIGNATURE_REJECTED")
        record = await self._owned(user_id, file_id)
        if record.scan_status != SCAN_CLEAN or not record.object_key.startswith(CLEAN_PREFIX):
            raise ApiError(409, "FILE_NOT_READY")
        await self._load_key(record)
        return record, self._parts.vault.read(file_id, record.object_key)

    # -- delete --------------------------------------------------------

    async def delete(self, user_id: uuid.UUID, file_id: uuid.UUID) -> None:
        """Row delete first, bytes through the purge job (C8 D1)."""
        await self._owned(user_id, file_id)
        if await self._parts.store.attached(file_id):
            raise ApiError(409, FILE_IN_USE)
        for derived in await self._parts.store.derived_files(file_id):
            await self._parts.store.delete_file(derived.id)
        deleted = await self._parts.store.delete_file(file_id)
        if not deleted:
            raise ApiError(404, "NOT_FOUND")
        await self.wake_purger()

    async def wake_purger(self) -> None:
        """The AFTER DELETE trigger queued the object keys of the deleted rows."""
        await self._jobs.send(JOB_PURGE, {})

    async def _load_key(self, record: FileRecord) -> None:
        """Conversation keys are loaded on first use (C3); after a restart that is here."""
        if record.conversation_id is not None:
            await self._parts.keys.conversation_dek(record.conversation_id)

    async def _owned(self, user_id: uuid.UUID, file_id: uuid.UUID) -> FileRecord:
        record = await self._parts.store.file_of_user(user_id, file_id)
        if record is None:
            raise ApiError(404, "NOT_FOUND")
        return record
