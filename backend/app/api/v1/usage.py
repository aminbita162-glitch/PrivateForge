"""Usage by day, week or month, budget state, quota and reset (C5, ADR-022, Phase 15 D4)."""

from __future__ import annotations

import os
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import Auth, CurrentPrincipal, require_reauth, require_role, require_unlocked
from app.api.v1 import API_PREFIX
from app.api.v1.files import Files
from app.core.errors import ApiError
from app.services.auth.service import ReauthScope
from app.services.usage.budget import BudgetService
from app.services.usage.periods import Period, report_start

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


class PeriodItem(TotalItem):
    start: datetime


class UsageReply(BaseModel):
    budget: list[WindowItem]
    #: PF_MONTHLY_BUDGET_USD of the host, and the lower quota of the owner.
    limit_usd: Decimal
    quota_usd: Decimal | None
    #: Reasons of an open circuit breaker (empty = closed).
    circuit_open: list[str]
    #: Totals of the current month.
    month: list[TotalItem]
    period: Period
    #: Start of the oldest period of `series`; periods without a request are missing in it.
    since: datetime
    series: list[PeriodItem]


class SessionUsageReply(BaseModel):
    tokens_in: int
    tokens_out: int
    backend_rss_bytes: int | None


def _backend_rss_bytes() -> int | None:
    try:
        resident_pages = Path("/proc/self/statm").read_text().split()[1]
        return int(resident_pages) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, IndexError, ValueError):
        return None


@router.get("/session")
async def session_usage(auth: Auth, principal: CurrentPrincipal) -> SessionUsageReply:
    tokens_in, tokens_out = auth.sessions.token_usage(principal.session.id)
    return SessionUsageReply(
        tokens_in=tokens_in, tokens_out=tokens_out, backend_rss_bytes=_backend_rss_bytes()
    )


class DataUsageReply(BaseModel):
    stored_bytes: int


@router.get("/data")
async def data_usage(files: Files, principal: CurrentPrincipal) -> DataUsageReply:
    return DataUsageReply(stored_bytes=await files.stored_bytes(principal.user.id))


class QuotaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: None removes the quota.
    monthly_usd: Annotated[Decimal, Field(ge=0, le=100_000, decimal_places=2)] | None


@router.get("")
async def usage(budget: Budget, principal: CurrentPrincipal, period: Period = "day") -> UsageReply:
    status = await budget.status()
    totals = await budget.month_totals(principal.user.id)
    series = await budget.report(principal.user.id, period)
    return UsageReply(
        budget=[WindowItem.model_validate(row, from_attributes=True) for row in status.windows],
        limit_usd=status.limit_usd,
        quota_usd=status.quota_usd,
        circuit_open=status.trips,
        month=[TotalItem.model_validate(row, from_attributes=True) for row in totals],
        period=period,
        since=report_start(budget.clock.now(), period),
        series=[PeriodItem.model_validate(row, from_attributes=True) for row in series],
    )


_OVERRIDE: Final = [
    Depends(require_role("owner", "admin")),
    Depends(require_reauth(ReauthScope.BUDGET_OVERRIDE)),
]


@router.post("/budget/reset", dependencies=_OVERRIDE, status_code=204)
async def reset_budget(budget: Budget, principal: CurrentPrincipal) -> None:
    await budget.reset(principal.user.id)


@router.put("/budget/quota", dependencies=_OVERRIDE, status_code=204)
async def set_quota(body: QuotaBody, budget: Budget, principal: CurrentPrincipal) -> None:
    """A monthly budget below the limit of the host; it counts for the next request on."""
    await budget.set_quota(principal.user.id, body.monthly_usd)
