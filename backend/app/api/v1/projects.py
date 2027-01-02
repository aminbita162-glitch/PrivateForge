"""Projects, repository import and the document library (C5, Phase 13 D5, D6)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Final, Literal, Self

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.deps import CurrentPrincipal, require_csrf, require_unlocked
from app.api.v1 import API_PREFIX
from app.api.v1.chat import Chat
from app.api.v1.files import MAX_NAME_CHARS, FileItem, Files, FilesReply, file_item
from app.core.errors import ApiError
from app.services.projects.service import DocumentView, ProjectService, ProjectView

router = APIRouter(prefix=API_PREFIX)

_CSRF: Final = [Depends(require_csrf)]
MAX_INSTRUCTIONS: Final = 8000


def project_service(
    request: Request, _unlocked: Annotated[None, Depends(require_unlocked)]
) -> ProjectService:
    """The process project service; 503 without a database."""
    service = request.app.state.projects
    if not isinstance(service, ProjectService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Projects = Annotated[ProjectService, Depends(project_service)]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Instructions = Annotated[str, Field(max_length=MAX_INSTRUCTIONS)]
Sensitivity = Literal["PUBLIC", "SENSITIVE", "LOCAL_ONLY"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectBody(_Body):
    name: Name
    instructions: Instructions | None = None
    default_profile_id: uuid.UUID | None = None
    default_sensitivity: Sensitivity = "SENSITIVE"


class ProjectPatch(_Body):
    """Only the fields that are sent change."""

    name: Name = "-"
    instructions: Instructions | None = None
    default_profile_id: uuid.UUID | None = None
    default_sensitivity: Sensitivity = "SENSITIVE"


class ProjectItem(BaseModel):
    id: uuid.UUID
    name: str
    instructions: str | None
    default_profile_id: uuid.UUID | None
    default_sensitivity: str
    created_at: datetime


class ProjectsReply(BaseModel):
    projects: list[ProjectItem]


class ArchiveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    file_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if (self.file_id is None) == (self.message_id is None):
            msg = "choose a file or a message"
            raise ValueError(msg)
        return self


class ImportReport(BaseModel):
    """What a repository import left out; files with credentials by name only."""

    refused: str | None = None
    files: int = 0
    secret_files: list[str] = []
    secrets: int = 0
    links: int = 0
    skipped: int = 0


class DocumentItem(BaseModel):
    id: uuid.UUID
    title: str
    mime: str
    size: int
    #: processing, ready or failed.
    state: str
    chunks: int
    embedded: int
    project_id: uuid.UUID | None
    created_at: datetime
    report: ImportReport | None


class DocumentsReply(BaseModel):
    documents: list[DocumentItem]


def _project(view: ProjectView) -> ProjectItem:
    row = view.row
    return ProjectItem(
        id=row.id,
        name=view.name,
        instructions=view.instructions,
        default_profile_id=row.default_profile_id,
        default_sensitivity=row.default_sensitivity,
        created_at=row.created_at,
    )


def _document(view: DocumentView) -> DocumentItem:
    row = view.row
    return DocumentItem(
        id=row.id,
        title=view.title,
        mime=row.mime,
        size=row.size,
        state=view.state,
        chunks=row.chunks,
        embedded=row.embedded,
        project_id=row.project_id,
        created_at=row.created_at,
        report=None if view.report is None else ImportReport.model_validate(view.report),
    )


def _sent(body: ProjectBody | ProjectPatch) -> dict[str, Any]:
    return {name: getattr(body, name) for name in body.model_fields_set}


# -- projects ------------------------------------------------------------------


@router.get("/projects")
async def list_projects(projects: Projects, principal: CurrentPrincipal) -> ProjectsReply:
    views = await projects.all(principal.user.id)
    return ProjectsReply(projects=[_project(view) for view in views])


@router.post("/projects", dependencies=_CSRF, status_code=201)
async def create_project(
    body: ProjectBody, projects: Projects, principal: CurrentPrincipal
) -> ProjectItem:
    return _project(await projects.create(principal.user.id, _sent(body)))


@router.patch("/projects/{project_id}", dependencies=_CSRF)
async def update_project(
    project_id: uuid.UUID, body: ProjectPatch, projects: Projects, principal: CurrentPrincipal
) -> ProjectItem:
    return _project(await projects.update(principal.user.id, project_id, _sent(body)))


@router.delete("/projects/{project_id}", dependencies=_CSRF, status_code=204)
async def delete_project(
    project_id: uuid.UUID,
    projects: Projects,
    principal: CurrentPrincipal,
    documents: Annotated[Literal["keep", "delete"], Query()],
) -> None:
    """What happens to the documents has no default: the user has to choose (D5)."""
    await projects.delete(principal.user.id, project_id, documents=documents == "delete")


@router.get("/projects/{project_id}/archive")
async def list_project_archive(
    project_id: uuid.UUID, projects: Projects, files: Files, principal: CurrentPrincipal
) -> FilesReply:
    user_id = principal.user.id
    await projects.record(user_id, project_id)
    return FilesReply(
        files=[file_item(view) for view in await files.project_archive(user_id, project_id)]
    )


@router.post("/projects/{project_id}/archive", dependencies=_CSRF, status_code=201)
async def save_project_archive(
    project_id: uuid.UUID,
    body: ArchiveBody,
    chat: Chat,
    files: Files,
    principal: CurrentPrincipal,
) -> FileItem:
    user_id = principal.user.id
    conversation = await chat.conversations.record(user_id, body.conversation_id)
    if conversation.project_id != project_id:
        raise ApiError(404, "NOT_FOUND")
    if body.file_id is not None:
        view = await files.copy_to_archive(user_id, project_id, conversation.id, body.file_id)
    elif body.message_id is not None:
        text = await chat.conversations.archive_output(user_id, conversation.id, body.message_id)
        data = json.dumps({"content": text}, ensure_ascii=False).encode()
        view = await files.save_archive(
            user_id, project_id, body.message_id, f"response-{body.message_id}.json", data
        )
    else:
        raise ApiError(422, "VALIDATION_ERROR")
    return file_item(view)


@router.post("/projects/{project_id}/import", dependencies=_CSRF, status_code=201)
async def import_repository(
    project_id: uuid.UUID,
    upload: Annotated[UploadFile, File()],
    projects: Projects,
    principal: CurrentPrincipal,
) -> DocumentItem:
    """A zip archive of a repository; it is read in the sandbox of the worker."""
    content, name = await upload.read(), (upload.filename or "")[:MAX_NAME_CHARS]
    view = await projects.import_repository(principal.user.id, project_id, name, content)
    return _document(view)


# -- documents -----------------------------------------------------------------


@router.get("/documents")
async def list_documents(projects: Projects, principal: CurrentPrincipal) -> DocumentsReply:
    views = await projects.documents(principal.user.id)
    return DocumentsReply(documents=[_document(view) for view in views])


@router.post("/documents", dependencies=_CSRF, status_code=201)
async def add_document(
    upload: Annotated[UploadFile, File()],
    projects: Projects,
    principal: CurrentPrincipal,
    project_id: Annotated[uuid.UUID | None, Form()] = None,
) -> DocumentItem:
    content, name = await upload.read(), (upload.filename or "")[:MAX_NAME_CHARS]
    return _document(await projects.add_document(principal.user.id, project_id, name, content))


@router.get("/documents/{document_id}")
async def get_document(
    document_id: uuid.UUID, projects: Projects, principal: CurrentPrincipal
) -> DocumentItem:
    return _document(await projects.document(principal.user.id, document_id))


@router.delete("/documents/{document_id}", dependencies=_CSRF, status_code=204)
async def delete_document(
    document_id: uuid.UUID, projects: Projects, principal: CurrentPrincipal
) -> None:
    await projects.delete_document(principal.user.id, document_id)
