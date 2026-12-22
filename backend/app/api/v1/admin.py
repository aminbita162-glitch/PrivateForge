"""GET /admin/health: self-test results for the owner (C5, ADD-09)."""

from __future__ import annotations

from typing import Final, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.api.deps import require_role
from app.api.v1 import API_PREFIX
from app.services.selftest import CheckResult, SelfTest

router = APIRouter(prefix=f"{API_PREFIX}/admin")
_ADMIN: Final = [Depends(require_role("owner", "admin"))]


class AdminHealthReply(BaseModel):
    checks: dict[str, CheckResult]
    #: Locked until the privacy gateway exists (Phase 10), whatever the checks say.
    external_providers: Literal["locked"]
    reasons: list[str]


@router.get("/health", dependencies=_ADMIN)
async def admin_health(request: Request) -> AdminHealthReply:
    selftest: SelfTest = request.app.state.selftest
    checks = await selftest.checks()
    failed = [name for name, result in checks.items() if result != "ok"]
    return AdminHealthReply(
        checks=checks,
        external_providers="locked",
        reasons=["EXTERNAL_PROVIDER_DISABLED", *failed],
    )
