"""Persistence contract of projects and documents (C2). SQL in app.db.projectstore."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.core.crypto.columns import Sealed


@dataclass(frozen=True)
class ProjectRecord:
    id: uuid.UUID
    user_id: uuid.UUID
    name_enc: Sealed = field(repr=False)
    created_at: datetime
    instructions_enc: Sealed | None = field(default=None, repr=False)
    default_profile_id: uuid.UUID | None = None
    default_sensitivity: str = "SENSITIVE"


@dataclass(frozen=True)
class LibraryRow:
    """A document of the library (key scope user_global) with the state of its file."""

    id: uuid.UUID
    file_id: uuid.UUID
    title_enc: Sealed | None = field(repr=False)
    status: str
    mime: str
    size: int
    scan_status: str
    parse_status: str
    created_at: datetime
    #: Report of a repository import.
    report_enc: Sealed | None = field(default=None, repr=False)
    project_id: uuid.UUID | None = None
    chunks: int = 0
    #: Chunks that have a vector.
    embedded: int = 0


class ProjectStore(Protocol):
    async def projects(self, user_id: uuid.UUID) -> list[ProjectRecord]:
        """Newest first."""
        ...

    async def project(self, user_id: uuid.UUID, project_id: uuid.UUID) -> ProjectRecord | None: ...

    async def insert_project(self, row: ProjectRecord) -> None: ...

    async def update_project(
        self, project_id: uuid.UUID, values: Mapping[str, object], floor: tuple[str, ...]
    ) -> None:
        """Change a project. In the same transaction every conversation of the project whose
        sensitivity is one of `floor` gets the new default of the project."""
        ...

    async def delete_project(self, user_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        """Its conversations stay, without a project; the documents are not touched."""
        ...

    async def link(self, project_id: uuid.UUID, document_id: uuid.UUID) -> None: ...

    async def library(
        self, user_id: uuid.UUID, document_id: uuid.UUID | None = None
    ) -> list[LibraryRow]:
        """All documents of the library, or this one; newest first."""
        ...
