"""The LOCKED gate over /api/* (C3, D2): data routes answer 423 until unlocked."""

from __future__ import annotations

import os

import httpx
from fastapi import FastAPI

from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.main import create_app
from tests.core.crypto.fakes import MemoryKeyStore
from tests.http_client import AppClient


async def _status(app: FastAPI, path: str) -> int:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(path)
        return response.status_code


def test_data_routes_are_locked_by_default(client: AppClient) -> None:
    response = client.get("/api/v1/conversations")
    assert response.status_code == 423
    error = response.json()["error"]
    assert error["code"] == "LOCKED"
    assert error["message"] == "Locked"
    assert error["request_id"] == response.headers["x-request-id"]


def test_health_is_exempt_while_locked(client: AppClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["keys"] == "locked"


def test_non_api_routes_pass_while_locked(client: AppClient) -> None:
    """Only /api/* is gated; other ASGI paths are not the gate's business."""
    response = client.get("/definitely-not-api")
    assert response.status_code == 404


def test_unlocked_data_routes_reach_the_router(unlocked_client: AppClient) -> None:
    response = unlocked_client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_gate_is_dynamic_not_captured_at_startup() -> None:
    """The gate reads the live manager: unlocking opens the routes (non-vacuous)."""
    app = create_app(settings=Settings(env="test"), key_store=MemoryKeyStore())
    keys = app.state.key_manager.keys
    assert isinstance(keys, KeyService)
    assert await _status(app, "/api/v1/does-not-exist") == 423
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    try:
        assert await _status(app, "/api/v1/does-not-exist") == 404
    finally:
        keys.lock()
