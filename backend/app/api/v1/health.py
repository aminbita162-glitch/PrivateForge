"""GET /api/v1/health: liveness only, no internals."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import API_PREFIX

router = APIRouter(prefix=API_PREFIX)


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
