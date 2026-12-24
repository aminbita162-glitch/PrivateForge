"""Memory routes (C5, C9): the user writes, switches and deletes every note."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import CurrentPrincipal, require_csrf, require_unlocked
from app.api.v1 import API_PREFIX
from app.core.errors import ApiError
from app.services.rag.memory import MemoryService, MemoryView

router = APIRouter(prefix=API_PREFIX)

_CSRF: Final = [Depends(require_csrf)]
MAX_NOTE: Final = 2000


def memory_service(
    request: Request, _unlocked: Annotated[None, Depends(require_unlocked)]
) -> MemoryService:
    """The process memory service; 503 without a database."""
    service = request.app.state.memory
    if not isinstance(service, MemoryService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Memory = Annotated[MemoryService, Depends(memory_service)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MemoryBody(_Body):
    content: Annotated[str, Field(min_length=1, max_length=MAX_NOTE)]


class MemoryPatch(_Body):
    enabled: bool


class MemoryItem(BaseModel):
    id: uuid.UUID
    content: str
    enabled: bool
    source: str
    created_at: datetime


class MemoryReply(BaseModel):
    items: list[MemoryItem]


def _item(view: MemoryView) -> MemoryItem:
    row = view.row
    return MemoryItem(
        id=row.id,
        content=view.content,
        enabled=row.enabled,
        source=row.source,
        created_at=row.created_at,
    )


@router.get("/memory")
async def list_memory(memory: Memory, principal: CurrentPrincipal) -> MemoryReply:
    return MemoryReply(items=[_item(view) for view in await memory.items(principal.user.id)])


@router.post("/memory", dependencies=_CSRF, status_code=201)
async def create_memory(
    body: MemoryBody, memory: Memory, principal: CurrentPrincipal
) -> MemoryItem:
    return _item(await memory.create(principal.user.id, body.content))


@router.patch("/memory/{item_id}", dependencies=_CSRF, status_code=204)
async def switch_memory(
    item_id: uuid.UUID, body: MemoryPatch, memory: Memory, principal: CurrentPrincipal
) -> None:
    await memory.enable(principal.user.id, item_id, body.enabled)


@router.delete("/memory/{item_id}", dependencies=_CSRF, status_code=204)
async def delete_memory(item_id: uuid.UUID, memory: Memory, principal: CurrentPrincipal) -> None:
    await memory.delete(principal.user.id, item_id)
