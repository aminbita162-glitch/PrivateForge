"""Route audit, lock state, rate limits, body limits and client address (D1, D4)."""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from starlette.requests import Request

from app.api.deps import (
    INTERNAL_ROUTES,
    PUBLIC_ROUTES,
    require_csrf,
    require_same_origin,
    require_session,
    session_for_setup,
)
from app.core.bodylimit import MAX_BODY
from app.core.client import client_ip
from app.core.clock import FrozenClock
from app.core.config import Settings
from app.core.ratelimit import RATE_RULES, RateLimiter
from app.main import create_app
from app.services.auth.throttle import KeyedLocks, lock_seconds
from app.services.auth.tokens import Fingerprinter
from tests.auth.conftest import EMAIL, Browser, Login, World, error_code
from tests.auth.fakes import MemoryAuthStore
from tests.core.crypto.fakes import MemoryKeyStore

#: Routes a user may call before the first-login setup is finished.
SETUP_ROUTES = {
    "/api/v1/auth/me",
    "/api/v1/auth/logout",
    "/api/v1/auth/password/change",
    "/api/v1/auth/totp/enroll",
    "/api/v1/auth/totp/verify",
}


def calls(dependant: Dependant) -> Iterator[Callable[..., object] | None]:
    for item in dependant.dependencies:
        yield item.call
        yield from calls(item)


def api_routes(app: FastAPI) -> list[APIRoute]:
    found: list[APIRoute] = []
    pending: list[object] = list(app.router.routes)
    while pending:
        route = pending.pop()
        if isinstance(route, APIRoute):
            found.append(route)
            continue
        nested = getattr(route, "routes", None) or getattr(
            getattr(route, "original_router", None), "routes", []
        )
        pending.extend(nested)
    return found


def test_every_route_is_guarded(world: World) -> None:
    routes = api_routes(world.app)
    assert {route.path for route in routes} > PUBLIC_ROUTES
    assert len(routes) >= 12
    internal = [route for route in routes if route.path in INTERNAL_ROUTES]
    assert [(route.path, route.methods) for route in internal] == [("/metrics", {"GET"})]
    for route in routes:
        used = set(calls(route.dependant))
        if route.path not in PUBLIC_ROUTES | INTERNAL_ROUTES:
            guard = session_for_setup if route.path in SETUP_ROUTES else require_session
            assert guard in used, route.path
        if (route.methods or set()) - {"GET", "HEAD"}:
            check = require_same_origin if route.path in PUBLIC_ROUTES else require_csrf
            assert check in used, route.path


async def test_auth_routes_answer_423_while_locked(ready: World, login: Login) -> None:
    browser = await login()
    ready.app.state.key_manager.keys.lock()
    for reply in (
        await browser.get("/auth/me"),
        await browser.post("/auth/login", {"email": EMAIL, "password": "x"}),
    ):
        assert (reply.status_code, error_code(reply)) == (423, "LOCKED")
        assert reply.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("content", [None, b"short"])
async def test_auth_is_unavailable_without_a_pepper(
    tmp_path: Path, clock: FrozenClock, log_stream: io.StringIO, content: bytes | None
) -> None:
    pepper = tmp_path / "pepper"
    if content is not None:
        pepper.write_bytes(content)
    app = create_app(
        settings=Settings(env="test", kdf_test_params=True, pepper_file=pepper),
        clock=clock,
        log_stream=log_stream,
        key_store=MemoryKeyStore(),
        auth_store=MemoryAuthStore(clock),
    )
    keys = app.state.key_manager.keys
    kek = b"k" * 32
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    reply = await Browser(app, "203.0.113.7", "ua").get("/auth/me")
    assert (reply.status_code, error_code(reply)) == (503, "SERVICE_UNAVAILABLE")


async def test_login_rate_limit_per_address(ready: World) -> None:
    browser = ready.browser()
    body = {"email": EMAIL, "password": ready.password}
    for _ in range(5):
        assert (await browser.post("/auth/login", body)).status_code == 200
    limited = await browser.post("/auth/login", body)
    assert (limited.status_code, limited.headers["retry-after"]) == (429, "12")
    assert error_code(limited) == "RATE_LIMITED"
    assert (await ready.browser(ip="198.51.100.3").post("/auth/login", body)).status_code == 200
    ready.clock.advance(12)
    assert (await browser.post("/auth/login", body)).status_code == 200


async def test_user_rules_apply_with_a_session(ready: World, login: Login) -> None:
    """The rule counts every request, here to a service without storage."""
    browser = await login()
    for _ in range(10):
        assert (await browser.post("/voice/transcribe")).status_code == 503
    limited = await browser.post("/voice/transcribe")
    assert (limited.status_code, limited.headers["retry-after"]) == (429, "6")


def test_rate_rules_are_the_c4_values(clock: FrozenClock) -> None:
    limiter = RateLimiter(clock)
    conversation = uuid.uuid4()
    for path, by, limit in (
        ("/api/v1/auth/login", "ip", 5),
        (f"/api/v1/conversations/{conversation}/messages", "user", 30),
        ("/api/v1/files", "user", 20),
        ("/api/v1/voice/transcribe", "user", 10),
    ):
        rule = next(r for r in RATE_RULES if r.pattern.match(path))
        assert (rule.by, rule.per_minute) == (by, limit)
        assert [limiter.check(rule.by, "POST", path, "s") for _ in range(limit)] == [0] * limit
        assert limiter.check(rule.by, "POST", path, "s") > 0
        assert limiter.check(rule.by, "GET", path, "s") == 0
        assert limiter.check(rule.by, "POST", path, "other") == 0


def test_idle_buckets_are_pruned(clock: FrozenClock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.ratelimit._PRUNE_AT", 3)
    limiter = RateLimiter(clock)
    for index in range(3):
        limiter.retry_after(RATE_RULES[0], str(index))
    clock.advance(60)
    limiter.retry_after(RATE_RULES[0], "new")
    assert len(limiter._buckets) == 1


async def test_body_limits(ready: World) -> None:
    http = ready.browser().http

    async def stream() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b"x" * (MAX_BODY // 2)

    url = "/api/v1/auth/login"
    json_type = {"Content-Type": "application/json", "Origin": "https://pf.test"}
    form = {"Content-Type": "multipart/form-data; boundary=x"}
    declared = await http.post(url, content=b"x" * (MAX_BODY + 1), headers=json_type)
    chunked = await http.post(url, content=stream(), headers=json_type)
    undeclared = await http.post(url, content=stream(), headers=form)
    invalid = await http.post(url, content=b"{}", headers={**json_type, "Content-Length": "-1"})
    too_big = await http.post(url, headers={**form, "Content-Length": str(26 * 1024 * 1024)})
    replies = (declared, chunked, undeclared, invalid, too_big)
    assert [reply.status_code for reply in replies] == [413, 413, 400, 400, 413]


@pytest.mark.parametrize(
    ("peer", "forwarded", "expected"),
    [
        ("172.30.0.2", "203.0.113.9", "203.0.113.9"),
        ("172.30.0.2", "10.9.9.9, 203.0.113.9", "203.0.113.9"),
        ("172.30.0.2", "garbage", "172.30.0.2"),
        ("172.30.0.2", None, "172.30.0.2"),
        ("8.8.8.8", "203.0.113.9", "8.8.8.8"),
        (None, "203.0.113.9", "unknown"),
    ],
)
def test_client_address(peer: str | None, forwarded: str | None, expected: str) -> None:
    headers = [] if forwarded is None else [(b"x-forwarded-for", forwarded.encode())]
    client = None if peer is None else (peer, 1)
    assert client_ip(Request({"type": "http", "headers": headers, "client": client})) == expected


def test_lock_schedule() -> None:
    assert [lock_seconds(n) for n in (0, 4, 5, 6, 7, 10, 11, 500)] == [
        0,
        0,
        60,
        120,
        240,
        1920,
        3600,
        3600,
    ]


async def test_keyed_locks_are_released() -> None:
    locks = KeyedLocks()
    async with locks.hold("a"), locks.hold("b"):
        assert len(locks) == 2
    assert len(locks) == 0


def test_fingerprints_are_keyed_and_labelled() -> None:
    one, two = Fingerprinter(b"a" * 32), Fingerprinter(b"b" * 32)
    assert one.client("x", "x").ip_hash != one.client("x", "x").ua_hash
    assert one.client("x", "x") != two.client("x", "x")
    assert one.account_key("A@test.invalid") == one.account_key("a@test.invalid")
