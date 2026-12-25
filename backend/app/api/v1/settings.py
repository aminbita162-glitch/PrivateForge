"""Settings of the user: watchlist, glossary and default sensitivity (Phase 15 D6)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.deps import CurrentPrincipal, require_reauth, require_unlocked
from app.api.v1 import API_PREFIX
from app.core.errors import ApiError
from app.services.auth.service import ReauthScope
from app.services.chat.service import ChatService
from app.services.usersettings import UserSettings, UserSettingsService

router = APIRouter(prefix=f"{API_PREFIX}/settings")


def settings_service(
    request: Request, _unlocked: Annotated[None, Depends(require_unlocked)]
) -> UserSettingsService:
    service = request.app.state.user_settings
    if not isinstance(service, UserSettingsService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Service = Annotated[UserSettingsService, Depends(settings_service)]


@router.get("")
async def read_settings(service: Service, principal: CurrentPrincipal) -> UserSettings:
    return await service.get(principal.user.id)


@router.put("", dependencies=[Depends(require_reauth(ReauthScope.POLICY_CHANGE))], status_code=204)
async def write_settings(
    body: UserSettings, request: Request, service: Service, principal: CurrentPrincipal
) -> None:
    """Replaces all of them. Fewer terms or a lower default weaken the protection (reauth)."""
    chat: ChatService | None = request.app.state.chat
    if chat is None:
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    await service.save(principal.user.id, body, chat.redactor)
