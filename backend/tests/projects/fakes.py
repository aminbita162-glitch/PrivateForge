"""In-memory ProjectStore over the twins of the chat and file stores."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from app.services.chat.store import ProjectDefaults
from app.services.projects.store import LibraryRow, ProjectRecord
from tests.chat.fakes import MemoryChatStore
from tests.files.fakes import MemoryDocumentStore, MemoryFileStore


class MemoryProjectStore:
    def __init__(
        self, chat: MemoryChatStore, files: MemoryFileStore, documents: MemoryDocumentStore
    ) -> None:
        self.chat, self.files, self.documents = chat, files, documents
        self.rows: dict[uuid.UUID, ProjectRecord] = {}
        self.links: dict[uuid.UUID, uuid.UUID] = {}

    def _share(self, row: ProjectRecord) -> None:
        defaults = ProjectDefaults(row.default_sensitivity, row.default_profile_id)
        self.chat.projects[row.user_id, row.id] = defaults

    async def projects(self, user_id: uuid.UUID) -> list[ProjectRecord]:
        return [row for row in self.rows.values() if row.user_id == user_id][::-1]

    async def project(self, user_id: uuid.UUID, project_id: uuid.UUID) -> ProjectRecord | None:
        row = self.rows.get(project_id)
        return row if row is not None and row.user_id == user_id else None

    async def insert_project(self, row: ProjectRecord) -> None:
        self.rows[row.id] = row
        self._share(row)

    async def update_project(
        self, project_id: uuid.UUID, values: Mapping[str, object], floor: tuple[str, ...]
    ) -> None:
        changes: dict[str, Any] = dict(values)
        row = self.rows[project_id] = replace(self.rows[project_id], **changes)
        self._share(row)
        for key, conversation in self.chat.rows.items():
            if conversation.project_id == project_id and conversation.sensitivity in floor:
                self.chat.rows[key] = replace(conversation, sensitivity=row.default_sensitivity)

    async def delete_project(self, user_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        if await self.project(user_id, project_id) is None:
            return False
        del self.rows[project_id]
        del self.chat.projects[user_id, project_id]
        self.links = {key: value for key, value in self.links.items() if value != project_id}
        for key, conversation in self.chat.rows.items():
            if conversation.project_id == project_id:
                self.chat.rows[key] = replace(conversation, project_id=None)
        return True

    async def link(self, project_id: uuid.UUID, document_id: uuid.UUID) -> None:
        self.links[document_id] = project_id

    async def library(
        self, user_id: uuid.UUID, document_id: uuid.UUID | None = None
    ) -> list[LibraryRow]:
        found = []
        for row in self.documents.documents.values():
            file = self.files.rows.get(row.file_id)
            if file is None or row.user_id != user_id or document_id not in (None, row.id):
                continue
            found.append(
                LibraryRow(
                    id=row.id,
                    file_id=file.id,
                    title_enc=row.title_enc,
                    status=row.status,
                    mime=file.mime,
                    size=file.size,
                    scan_status=file.scan_status,
                    parse_status=file.parse_status,
                    created_at=file.created_at,
                    report_enc=file.ocr_text_enc,
                    project_id=self.links.get(row.id),
                )
            )
        return found[::-1]
