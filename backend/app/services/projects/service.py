"""Projects (Phase 13 D5): name, instructions, defaults, documents and a sensitivity floor.

The default sensitivity of a project is the lowest one its conversations can have. It is
enforced where a conversation is created or joins a project, and raising it raises every
conversation of the project in the same transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final

from app.core.clock import Clock
from app.core.crypto.columns import ColumnRef, EncryptedJSON, EncryptedText, JSONValue, Sealed
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.files import validate
from app.services.files.service import Checked, FileService
from app.services.files.store import (
    PARSE_COMPLETED,
    PARSE_PENDING,
    DocumentRecord,
    DocumentStore,
    FileRecord,
)
from app.services.privacy.redaction import Redactor
from app.services.projects.store import LibraryRow, ProjectRecord, ProjectStore
from app.services.providers.registry import ProfileStore
from app.services.rag.index import IndexKeeper
from app.services.router.policy import LEVELS, level

#: State of a new document: its first page is still to be read (app.workers.process).
FIRST_PAGE: Final = "PAGE:0"
PROCESSING, READY, FAILED = "processing", "ready", "failed"


@dataclass(frozen=True)
class ProjectView:
    row: ProjectRecord
    name: str = field(repr=False)
    instructions: str | None = field(repr=False)


@dataclass(frozen=True)
class DocumentView:
    row: LibraryRow
    title: str = field(repr=False)
    state: str
    #: What a repository import read and left out.
    report: Mapping[str, JSONValue] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ProjectParts:
    store: ProjectStore
    documents: DocumentStore
    files: FileService
    profiles: ProfileStore
    index: IndexKeeper
    keys: KeyService
    redactor: Redactor
    clock: Clock
    new_id: Callable[[], uuid.UUID]


class ProjectService:
    def __init__(self, parts: ProjectParts) -> None:
        self._parts = parts
        self._store = parts.store
        self._keys = parts.keys

    # -- projects --------------------------------------------------------------

    async def _seal(self, column: str, project_id: uuid.UUID, text: str) -> Sealed:
        """Text of a project; a secret in it is masked before it is stored (C7)."""
        masked = await self._parts.redactor.mask_secrets(text)
        ref = ColumnRef("projects", column, project_id, self._keys.active_global())
        return await EncryptedText.seal(self._keys, ref, masked.text)

    def _open(self, table: str, column: str, row_id: uuid.UUID, sealed: Sealed) -> str:
        return EncryptedText.open(
            self._keys, table=table, column=column, row_id=row_id, sealed=sealed
        )

    def _view(self, row: ProjectRecord) -> ProjectView:
        instructions = row.instructions_enc
        return ProjectView(
            row,
            self._open("projects", "name_enc", row.id, row.name_enc),
            None
            if instructions is None
            else self._open("projects", "instructions_enc", row.id, instructions),
        )

    async def record(self, user_id: uuid.UUID, project_id: uuid.UUID) -> ProjectRecord:
        row = await self._store.project(user_id, project_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND")
        return row

    async def all(self, user_id: uuid.UUID) -> list[ProjectView]:
        return [self._view(row) for row in await self._store.projects(user_id)]

    async def create(self, user_id: uuid.UUID, values: Mapping[str, object]) -> ProjectView:
        project_id = self._parts.new_id()
        columns = await self._columns(project_id, values)
        name = columns.pop("name_enc")
        if not isinstance(name, Sealed):
            raise ApiError(422, "VALIDATION_ERROR")
        row = ProjectRecord(project_id, user_id, name, self._parts.clock.now())
        await self._store.insert_project(row)
        if columns:
            await self._store.update_project(project_id, columns, ())
        return self._view(await self.record(user_id, project_id))

    async def update(
        self, user_id: uuid.UUID, project_id: uuid.UUID, changes: Mapping[str, object]
    ) -> ProjectView:
        """`changes`: name, instructions, default_profile_id, default_sensitivity."""
        await self.record(user_id, project_id)
        columns = await self._columns(project_id, changes)
        floor: tuple[str, ...] = ()
        wanted = columns.get("default_sensitivity")
        if isinstance(wanted, str):
            floor = LEVELS[: level(wanted)]
        if columns:
            await self._store.update_project(project_id, columns, floor)
        return self._view(await self.record(user_id, project_id))

    async def _columns(
        self, project_id: uuid.UUID, values: Mapping[str, object]
    ) -> dict[str, object]:
        columns = dict(values)
        for name in ("name", "instructions"):
            if name in columns:
                text = columns.pop(name)
                columns[f"{name}_enc"] = (
                    await self._seal(f"{name}_enc", project_id, text)
                    if isinstance(text, str) and text
                    else None
                )
        profile = columns.get("default_profile_id")
        if isinstance(profile, uuid.UUID) and await self._parts.profiles.get(profile) is None:
            raise ApiError(422, "MODEL_UNKNOWN")
        return columns

    async def delete(self, user_id: uuid.UUID, project_id: uuid.UUID, *, documents: bool) -> None:
        """`documents`: delete the documents as well; otherwise they join the library."""
        await self.record(user_id, project_id)
        if documents:
            for row in await self._store.library(user_id):
                if row.project_id == project_id:
                    await self._remove(user_id, row)
        await self._store.delete_project(user_id, project_id)
        # The archive went with the project.
        await self._parts.files.wake_purger()

    # -- documents -------------------------------------------------------------

    async def documents(self, user_id: uuid.UUID) -> list[DocumentView]:
        return [self._document(row) for row in await self._store.library(user_id)]

    async def document(self, user_id: uuid.UUID, document_id: uuid.UUID) -> DocumentView:
        rows = await self._store.library(user_id, document_id)
        if not rows:
            raise ApiError(404, "NOT_FOUND")
        return self._document(rows[0])

    async def add_document(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None, name: str, content: bytes
    ) -> DocumentView:
        """A file for the library, or for a project."""
        check = self._parts.files.check(content)
        if check.is_image:
            raise ApiError(422, "FILE_TYPE_REJECTED")
        return await self._add(user_id, project_id, name, Checked(content, check))

    async def import_repository(
        self, user_id: uuid.UUID, project_id: uuid.UUID, name: str, content: bytes
    ) -> DocumentView:
        """The only place that accepts a zip archive (C8)."""
        return await self._add(
            user_id, project_id, name, Checked(content, validate.check_repository(content))
        )

    async def _add(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None, name: str, upload: Checked
    ) -> DocumentView:
        if project_id is not None:
            await self.record(user_id, project_id)
        document_id = self._parts.new_id()

        async def stored(row: FileRecord) -> None:
            """Before the job starts, so that the worker finds this document and its project."""
            ref = ColumnRef("documents", "title_enc", document_id, self._keys.active_global())
            sealed = await EncryptedText.seal(self._keys, ref, name)
            await self._parts.documents.insert_document(
                DocumentRecord(document_id, user_id, row.id, sealed, FIRST_PAGE)
            )
            if project_id is not None:
                await self._store.link(project_id, document_id)

        await self._parts.files.store(user_id, None, name, upload, stored)
        return await self.document(user_id, document_id)

    async def delete_document(self, user_id: uuid.UUID, document_id: uuid.UUID) -> None:
        await self._remove(user_id, (await self.document(user_id, document_id)).row)

    async def _remove(self, user_id: uuid.UUID, row: LibraryRow) -> None:
        """Rows with their vectors first, then at once the words; the bytes by the purge job."""
        await self._parts.files.delete(user_id, row.file_id)
        await self._parts.index.forget(row.id)

    def _document(self, row: LibraryRow) -> DocumentView:
        title = "" if row.title_enc is None else self._title(row.id, row.title_enc)
        state = {PARSE_PENDING: PROCESSING, PARSE_COMPLETED: READY}.get(row.parse_status, FAILED)
        report: JSONValue = None
        if row.mime == validate.REPOSITORY_MIME and row.report_enc is not None:
            report = EncryptedJSON.open(
                self._keys,
                table="files",
                column="ocr_text_enc",
                row_id=row.file_id,
                sealed=row.report_enc,
            )
        return DocumentView(row, title, state, report if isinstance(report, dict) else None)

    def _title(self, document_id: uuid.UUID, sealed: Sealed) -> str:
        return self._open("documents", "title_enc", document_id, sealed)
