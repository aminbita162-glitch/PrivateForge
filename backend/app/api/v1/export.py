"""POST /admin/export (C5, Phase 16 D4): the encrypted archive as a download.

A full export is an operation of class C2, so the authorization of dual control is spent here.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Final

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from app.api.deps import CurrentPrincipal, require_reauth, require_role
from app.api.v1 import API_PREFIX
from app.api.v1.operations import Control, params_of
from app.core.errors import ApiError
from app.services.auth.service import ReauthScope
from app.services.export.age import AgeError
from app.services.export.service import Exporter
from app.services.operations.model import Kind

router = APIRouter(prefix=f"{API_PREFIX}/admin")
_HEADERS: Final = {
    "Content-Disposition": 'attachment; filename="privateforge-export.tar.age"',
    "Cache-Control": "no-store",
}


class ExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: An authorized full_export.
    operation_id: uuid.UUID
    #: The public age key that was requested.
    recipient: str


@router.post(
    "/export",
    dependencies=[Depends(require_role("owner")), Depends(require_reauth(ReauthScope.EXPORT))],
    response_class=StreamingResponse,
)
async def export_everything(
    body: ExportBody, request: Request, control: Control, principal: CurrentPrincipal
) -> StreamingResponse:
    exporter: Exporter | None = request.app.state.exporter
    if exporter is None:
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    params = params_of(Kind.FULL_EXPORT, {"recipient": body.recipient})
    actor = principal.user.id
    await control.claim(body.operation_id, Kind.FULL_EXPORT, params, actor=actor)
    stream = exporter.encrypted(actor, body.recipient, actor)
    try:
        first = await anext(stream)
    except (AgeError, StopAsyncIteration):
        raise ApiError(503, "EXPORT_FAILED") from None
    return StreamingResponse(
        _rest(first, stream), media_type="application/octet-stream", headers=_HEADERS
    )


async def _rest(first: bytes, stream: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """A failure in here breaks the connection, and age does not decrypt a cut file."""
    yield first
    async for chunk in stream:
        yield chunk
