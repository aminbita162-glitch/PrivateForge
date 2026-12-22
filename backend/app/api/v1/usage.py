"""Usage of the current month, budget state and reset (C5 usage group, ADR-022)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.api.deps import CurrentPrincipal, require_reauth, require_role, require_unlocked
from app.api.v1 import API_PREFIX
from app.core.errors import ApiError
from app.services.auth.service import ReauthScope
from app.services.usage.budget import BudgetService

router = APIRouter(prefix=f"{API_PREFIX}/usage")


def budget_service(
    request: Request, _unlocked: Annotated[None, Depends(require_unlocked)]
) -> BudgetService:
    service = request.app.state.budget
    if not isinstance(service, BudgetService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Budget = Annotated[BudgetService, Depends(budget_service)]


class WindowItem(BaseModel):
    window: str
    start: datetime
    cap_usd: Decimal
    spent_usd: Decimal
    reserved_usd: Decimal


class TotalItem(BaseModel):
    model_profile_id: uuid.UUID
    requests: int
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal


class UsageReply(BaseModel):
    budget: list[WindowItem]
    #: Reasons of an open circuit breaker (empty = closed).
    circuit_open: list[str]
    month: list[TotalItem]


@router.get("")
async def usage(budget: Budget, principal: CurrentPrincipal) -> UsageReply:
    status = await budget.status()
    totals = await budget.month_totals(principal.user.id)
    return UsageReply(
        budget=[WindowItem.model_validate(row, from_attributes=True) for row in status.windows],
        circuit_open=status.trips,
        month=[TotalItem.model_validate(row, from_attributes=True) for row in totals],
    )


@router.post(
    "/budget/reset",
    dependencies=[
        Depends(require_role("owner", "admin")),
        Depends(require_reauth(ReauthScope.BUDGET_OVERRIDE)),
    ],
    status_code=204,
)
async def reset_budget(budget: Budget, principal: CurrentPrincipal) -> None:
    await budget.reset(principal.user.id)
