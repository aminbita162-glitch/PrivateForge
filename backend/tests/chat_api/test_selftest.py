"""Startup self-test and GET /admin/health (ADD-09)."""

from __future__ import annotations

import asyncio

import pytest

from app.services import selftest
from app.services.selftest import SelfTest, database_uses_tls, direct_route_exists
from tests.auth.conftest import Login, World, error_code


async def yes() -> bool:
    return True


async def no() -> bool:
    return False


@pytest.mark.parametrize(
    ("route", "tls", "unlocked", "failed"),
    [
        (no, yes, True, []),
        (yes, yes, True, ["no_direct_route"]),
        (no, no, False, ["db_tls", "kek"]),
    ],
)
async def test_checks(route: object, tls: object, unlocked: bool, failed: list[str]) -> None:
    test = SelfTest(
        db_tls=yes if tls is yes else no,
        unlocked=lambda: unlocked,
        probe=yes if route is yes else no,
    )
    assert (await test.checks())["no_direct_route"] == "pending"
    await test.boot()
    checks = await test.checks()
    assert [name for name, result in checks.items() if result == "failed"] == failed
    assert checks["proxy_path"] == "disabled"


async def test_route_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    monkeypatch.setattr(selftest, "PUBLIC_HOST", "127.0.0.1")
    monkeypatch.setattr(selftest, "PUBLIC_PORT", server.sockets[0].getsockname()[1])
    assert await direct_route_exists() is True
    server.close()
    await server.wait_closed()
    assert await direct_route_exists() is False


async def test_no_database_is_no_tls() -> None:
    assert await database_uses_tls(None) is False


async def test_admin_health(ready: World, login: Login) -> None:
    browser = await login()
    reply = (await browser.get("/admin/health")).json()
    assert reply["external_providers"] == "locked"
    assert reply["checks"]["kek"] == "ok"
    assert reply["reasons"][0] == "EXTERNAL_PROVIDER_DISABLED"
    assert "db_tls" in reply["reasons"]
    ready.set_user(role="user")
    assert error_code(await browser.get("/admin/health")) == "FORBIDDEN"
