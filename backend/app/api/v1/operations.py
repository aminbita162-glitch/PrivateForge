"""Dual control of class C2 operations (ADR-017, Phase 16 D5): request, cancel, execute.

A request and an execution need a re-authentication each; the execution also needs the signature
of the offline key and a cooldown of 24 hours. Global purge and TOTP disable run here. A full
export then continues at POST /admin/export; the other kinds are work of the host, which claims
the authorization with pfctl.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import (
    Auth,
    CurrentPrincipal,
    require_csrf,
    require_reauth,
    require_role,
    require_unlocked,
)
from app.api.v1 import API_PREFIX
from app.api.v1.chat import Chat
from app.core.errors import ApiError
from app.services.auth.service import ReauthScope
from app.services.operations.model import (
    PHRASES,
    Kind,
    OperationRecord,
    Params,
    ParamsError,
    State,
    parse_params,
)
from app.services.operations.service import DualControl
from app.services.operations.work import ContentPurger

router = APIRouter(prefix=f"{API_PREFIX}/admin/operations")
_OWNER: Final = Depends(require_role("owner"))
_REAUTH: Final = Depends(require_reauth(ReauthScope.DUAL_CONTROL))


def dual_control(
    request: Request, _unlocked: Annotated[None, Depends(require_unlocked)]
) -> DualControl:
    service = request.app.state.operations
    if not isinstance(service, DualControl):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Control = Annotated[DualControl, Depends(dual_control)]


class OperationItem(BaseModel):
    id: uuid.UUID
    kind: Kind
    state: State
    requested_at: datetime
    executes_at: datetime
    expires_at: datetime
    #: The line that the offline key signs, followed by a line feed.
    line: str
    #: Created on the host without cooldown and signature.
    break_glass: bool


class KindItem(BaseModel):
    kind: Kind
    #: Has to be typed to request it.
    phrase: str


class OperationsReply(BaseModel):
    #: Id of the offline key; without one nothing can be requested (RB-10).
    offline_key: str | None
    kinds: list[KindItem]
    items: list[OperationItem]


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Kind
    params: dict[str, int | str] = Field(default={}, max_length=8)
    confirmation: str = Field(max_length=100)


class ExecuteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    params: dict[str, int | str] = Field(default={}, max_length=8)
    #: The content of the .minisig file.
    signature: str = Field(max_length=2000)


class ExecuteReply(BaseModel):
    #: AUTHORIZED: the export or the host finishes it.
    state: State


class Workers:
    """Services that carry out what the application does itself."""

    def __init__(self, auth: Auth, chat: Chat, principal: CurrentPrincipal) -> None:
        self.auth = auth
        self.chat = chat
        self.principal = principal


def _item(row: OperationRecord) -> OperationItem:
    unsigned = row.signature is None and row.state in {State.AUTHORIZED, State.EXECUTED}
    return OperationItem(
        id=row.id,
        kind=Kind(row.kind),
        state=State(row.state),
        requested_at=row.requested_at,
        executes_at=row.executes_at,
        expires_at=row.expires_at,
        line=row.line,
        break_glass=unsigned,
    )


def params_of(kind: Kind, values: dict[str, int | str]) -> Params:
    try:
        return parse_params(kind, values)
    except ParamsError:
        raise ApiError(422, "PARAMS_INVALID") from None


@router.get("", dependencies=[_OWNER])
async def list_operations(control: Control, principal: CurrentPrincipal) -> OperationsReply:
    key = await control.public_key(principal.user.id)
    return OperationsReply(
        offline_key=None if key is None else key.label,
        kinds=[KindItem(kind=kind, phrase=phrase) for kind, phrase in PHRASES.items()],
        items=[_item(row) for row in await control.all()],
    )


@router.post("", dependencies=[_OWNER, _REAUTH], status_code=201)
async def request_operation(
    body: RequestBody, control: Control, principal: CurrentPrincipal
) -> OperationItem:
    params = params_of(body.kind, body.params)
    row = await control.request(principal.user.id, body.kind, params, body.confirmation)
    return _item(row)


@router.post(
    "/{operation_id}/cancel", dependencies=[_OWNER, Depends(require_csrf)], status_code=204
)
async def cancel_operation(
    operation_id: uuid.UUID, control: Control, principal: CurrentPrincipal
) -> None:
    """Stopping something dangerous must be easy: no re-authentication."""
    await control.cancel(operation_id, principal.user.id)


@router.post("/{operation_id}/execute", dependencies=[_OWNER, _REAUTH])
async def execute_operation(
    operation_id: uuid.UUID,
    body: ExecuteBody,
    request: Request,
    control: Control,
    work: Annotated[Workers, Depends()],
) -> ExecuteReply:
    actor = work.principal.user.id
    row = await control.store.operation(operation_id)
    if row is None:
        raise ApiError(404, "NOT_FOUND")
    kind = Kind(row.kind)
    params = params_of(kind, body.params)
    await control.authorize(operation_id, params, body.signature, actor)
    if kind not in {Kind.GLOBAL_PURGE, Kind.TOTP_DISABLE}:
        return ExecuteReply(state=State.AUTHORIZED)
    await control.claim(operation_id, kind, params, actor=actor)
    if kind is Kind.TOTP_DISABLE:
        await work.auth.disable_totp(actor, work.principal.client)
        return ExecuteReply(state=State.EXECUTED)
    purger: ContentPurger = request.app.state.content_purger
    if request.app.state.temporary is not None:
        await request.app.state.temporary.close()
    await work.chat.purge_everything(lambda: purger.purge(actor, actor))
    if request.app.state.index is not None:
        # Documents and memory have no conversation; their words go here.
        await request.app.state.index.refresh()
    return ExecuteReply(state=State.EXECUTED)
