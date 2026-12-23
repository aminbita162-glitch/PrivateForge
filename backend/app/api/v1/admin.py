"""Admin routes: health, egress audit and the purge of a conversation (C5, C7.1, Phase 12 D9)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from app.api.deps import CurrentPrincipal, require_reauth, require_role, require_unlocked
from app.api.v1 import API_PREFIX
from app.api.v1.chat import Chat
from app.core.config import Settings
from app.core.errors import ApiError
from app.services.auth.service import ReauthScope
from app.services.privacy.attestation import EgressEntry, EgressReader
from app.services.selftest import CheckResult, SelfTest

router = APIRouter(prefix=f"{API_PREFIX}/admin")
_ADMIN: Final = [Depends(require_role("owner", "admin"))]


class AdminHealthReply(BaseModel):
    checks: dict[str, CheckResult]
    #: Available only when the owner enabled the provider and every check is ok.
    external_providers: Literal["locked", "available"]
    reasons: list[str]


@router.get("/health", dependencies=_ADMIN)
async def admin_health(request: Request) -> AdminHealthReply:
    selftest: SelfTest = request.app.state.selftest
    checks = await selftest.checks()
    settings: Settings = request.app.state.settings
    reasons = [name for name, result in checks.items() if result != "ok"]
    if settings.provider_mode != "openai" or not settings.external_provider_enabled:
        reasons.insert(0, "EXTERNAL_PROVIDER_DISABLED")
    return AdminHealthReply(
        checks=checks, external_providers="locked" if reasons else "available", reasons=reasons
    )


class EgressItem(BaseModel):
    """Metadata of one external send; there is no content to show."""

    id: int
    ts: datetime
    conversation_id: uuid.UUID | None
    provider: str | None
    model_id: str | None
    sensitivity: str | None
    redaction_counts: dict[str, int] | None
    payload_sha256: str | None
    status: str | None
    verified: bool


class EgressAuditReply(BaseModel):
    chain_ok: bool
    checked: int
    #: Rows of purged conversations: linked in the chain, but not recomputable.
    detached: int
    broken_id: int | None
    items: list[EgressItem]


def _egress_item(entry: EgressEntry) -> EgressItem:
    values = {name: getattr(entry, name) for name in EgressItem.model_fields}
    digest = entry.payload_sha256
    return EgressItem.model_validate(
        {**values, "payload_sha256": None if digest is None else digest.hex()}
    )


@router.get("/egress-audit", dependencies=_ADMIN)
async def egress_audit(
    request: Request,
    _unlocked: Annotated[None, Depends(require_unlocked)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> EgressAuditReply:
    reader: EgressReader | None = request.app.state.egress
    if reader is None:
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    page = await reader.page(limit)
    items = [_egress_item(entry) for entry in page.entries]
    report = page.report
    return EgressAuditReply(
        chain_ok=report.ok,
        checked=report.checked,
        detached=report.detached,
        broken_id=report.broken_id,
        items=items,
    )


class PurgeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID


@router.post(
    "/purge", dependencies=[*_ADMIN, Depends(require_reauth(ReauthScope.PURGE))], status_code=204
)
async def purge_conversation(body: PurgeBody, chat: Chat, principal: CurrentPrincipal) -> None:
    """Remove one of the caller's conversations with its files and keys, for good (D9)."""
    user_id = principal.user.id
    await chat.purge_conversation(user_id, body.conversation_id, user_id)
