"""Approvals of sanitized images (C5, C8 steps 7 and 8, Phase 12 D7)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.api.deps import CurrentPrincipal, require_csrf
from app.api.v1 import API_PREFIX
from app.api.v1.chat import Chat
from app.core.errors import ApiError
from app.services.chat.decisions import ApprovalView, ImageDecisions

router = APIRouter(prefix=f"{API_PREFIX}/approvals")

_CSRF: Final = [Depends(require_csrf)]


def image_decisions(chat: Chat) -> ImageDecisions:
    if chat.decisions is None:
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return chat.decisions


Decisions = Annotated[ImageDecisions, Depends(image_decisions)]


class ApprovalReply(BaseModel):
    """`hidden` says what was blacked out: numbers by kind, never a value."""

    id: uuid.UUID
    message_id: uuid.UUID
    file_id: uuid.UUID
    sanitized_sha256: str
    state: str
    expires_at: datetime
    preview_url: str
    hidden: dict[str, int]


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool


def _reply(view: ApprovalView) -> ApprovalReply:
    binding = view.approval.binding
    return ApprovalReply(
        id=view.approval.id,
        message_id=binding.message_id,
        file_id=binding.file_id,
        sanitized_sha256=binding.sha256.hex(),
        state=view.approval.state.value,
        expires_at=view.approval.expires_at,
        preview_url=f"{API_PREFIX}/files/{binding.file_id}",
        hidden=dict(view.hidden),
    )


@router.get("/{approval_id}")
async def get_approval(
    approval_id: uuid.UUID, principal: CurrentPrincipal, decisions: Decisions
) -> ApprovalReply:
    return _reply(await decisions.view(principal.user.id, approval_id))


@router.post("/{approval_id}/decision", dependencies=_CSRF)
async def decide_approval(
    approval_id: uuid.UUID, body: DecisionBody, principal: CurrentPrincipal, decisions: Decisions
) -> ApprovalReply:
    """409 when it was decided before, expired, or the stored picture is not the approved one."""
    view = await decisions.decide(principal.user.id, approval_id, approve=body.approve)
    return _reply(view)
