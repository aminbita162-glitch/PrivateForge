"""File routes (C5, C8 D1): upload, signed download URL, download, delete."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict
from starlette.responses import StreamingResponse

from app.api.deps import CurrentPrincipal, require_csrf, require_unlocked
from app.api.temporary import temporary_chat
from app.api.v1 import API_PREFIX
from app.core.errors import ApiError
from app.services.files.service import FileService, FileView
from app.services.files.store import SCAN_CLEAN

router = APIRouter(prefix=API_PREFIX)

_CSRF: Final = [Depends(require_csrf)]

#: Original names are stored encrypted; only their length is bounded here.
MAX_NAME_CHARS: Final = 200


def file_service(
    request: Request,
    _unlocked: Annotated[None, Depends(require_unlocked)],
    principal: CurrentPrincipal,
) -> FileService:
    """The service of the temporary chat that has the file, else the process service."""
    temporary = temporary_chat(request, principal.user.id)
    if temporary is not None:
        return temporary.files
    service = request.app.state.files
    if not isinstance(service, FileService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Files = Annotated[FileService, Depends(file_service)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FileItem(_Body):
    id: uuid.UUID
    mime: str
    size: int
    scan_status: str
    parse_status: str
    original_name: str | None
    created_at: datetime
    archive_source_id: uuid.UUID | None = None


class FileUploadReply(_Body):
    file: FileItem


class FilesReply(_Body):
    files: list[FileItem]


class FileReply(_Body):
    """The file and, once it is CLEAN, a single-use URL for its content (60 s)."""

    file: FileItem
    url: str | None


@router.post("/files", dependencies=_CSRF, status_code=201)
async def upload_file(
    request: Request,
    upload: Annotated[UploadFile, File()],
    principal: CurrentPrincipal,
    files: Files,
    conversation_id: Annotated[uuid.UUID | None, Form()] = None,
) -> FileUploadReply:
    """Quarantine an uploaded file (C8: allowlist, caps, encrypted q/ write)."""
    content = await upload.read()
    name = (upload.filename or "")[:MAX_NAME_CHARS]
    temporary = temporary_chat(request, principal.user.id, conversation_id)
    if temporary is not None:
        files = temporary.files
    view = await files.upload(
        user_id=principal.user.id,
        conversation_id=conversation_id,
        original_name=name,
        content=content,
    )
    return FileUploadReply(file=file_item(view))


@router.get("/files")
async def list_files(principal: CurrentPrincipal, files: Files) -> FilesReply:
    """The newest uploads of the user; files of temporary chats are in no list."""
    return FilesReply(files=[file_item(view) for view in await files.uploads(principal.user.id)])


@router.get("/conversations/{conversation_id}/files")
async def conversation_files(
    conversation_id: uuid.UUID, principal: CurrentPrincipal, files: Files
) -> FilesReply:
    views = await files.conversation_files(principal.user.id, conversation_id)
    return FilesReply(files=[file_item(view) for view in views])


@router.get("/files/{file_id}")
async def get_file(file_id: uuid.UUID, principal: CurrentPrincipal, files: Files) -> FileReply:
    """Status of a file; the signed URL exists for CLEAN files only (C5, C8)."""
    view = await files.status(principal.user.id, file_id)
    url = None
    if view.scan_status == SCAN_CLEAN:
        url = await files.download_url(principal.user.id, file_id)
    return FileReply(file=file_item(view), url=url)


@router.get("/files/{file_id}/download")
async def download_file(
    file_id: uuid.UUID,
    principal: CurrentPrincipal,
    files: Files,
    exp: Annotated[int, Query()],
    token: Annotated[str, Query(min_length=8, max_length=200)],
) -> StreamingResponse:
    """Stream the decrypted object; attachment, nosniff, never inline (C8)."""
    record, stream = await files.open_download(principal.user.id, file_id, exp=exp, token=token)
    return StreamingResponse(
        stream,
        media_type=record.mime,
        headers={
            # Caddy sets the same header for this path (C1.4). Browsers refuse an answer with
            # two different values, so there is no name here; the interface knows it.
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.delete("/files/{file_id}", dependencies=_CSRF, status_code=204)
async def delete_file(file_id: uuid.UUID, principal: CurrentPrincipal, files: Files) -> None:
    await files.delete(principal.user.id, file_id)


def file_item(view: FileView) -> FileItem:
    return FileItem(
        id=view.id,
        mime=view.mime,
        size=view.size,
        scan_status=view.scan_status,
        parse_status=view.parse_status,
        original_name=view.original_name,
        created_at=view.created_at,
        archive_source_id=view.archive_source_id,
    )
