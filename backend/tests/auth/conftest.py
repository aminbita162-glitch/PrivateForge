"""Fixtures of the auth tests: an unlocked app over in-memory stores and a browser."""

from __future__ import annotations

import io
import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from app.api.cookies import CSRF_COOKIE, SESSION_COOKIE
from app.api.deps import CSRF_HEADER
from app.core.clock import FrozenClock
from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.db.uuid7 import new_id
from app.main import create_app
from app.services.auth import totp
from app.services.auth.service import AuthService
from app.services.auth.store import UserRecord
from tests.auth.fakes import MemoryAuthStore
from tests.core.crypto.fakes import MemoryKeyStore

ORIGIN = "https://pf.test"
EMAIL = "owner@test.invalid"


@dataclass
class World:
    """Everything one auth test touches."""

    app: FastAPI
    auth: AuthService
    store: MemoryAuthStore
    clock: FrozenClock
    password: str
    slept: list[float] = field(default_factory=list)
    totp_secret: str = ""

    async def add_user(self, email: str = EMAIL, role: str = "owner", *, ready: bool) -> UserRecord:
        user = UserRecord(
            id=new_id(),
            email=email,
            password_hash=await self.auth._hasher.hash(self.password),
            must_change_password=not ready,
            totp_secret_enc=None,
            totp_enabled=False,
            totp_last_step=0,
            role=role,
            is_active=True,
        )
        async with self.store.begin() as tx:
            await tx.insert_user(user)
        return user

    def user(self, email: str = EMAIL) -> UserRecord:
        return next(u for u in self.store.tables.users.values() if u.email == email)

    def set_user(self, **changes: object) -> None:
        user = self.user()
        values = {**{n: getattr(user, n) for n in user.__dataclass_fields__}, **changes}
        self.store.tables.users[user.id] = UserRecord(**values)

    def code(self, offset: int = 0) -> str:
        return totp.code_at(self.totp_secret, totp.step_at(self.clock.now()) + offset)

    def browser(self, ip: str = "203.0.113.7", user_agent: str = "ua-1") -> Browser:
        return Browser(self.app, ip, user_agent)


class Browser:
    """An https client that behaves like the SPA: cookies, Origin, CSRF header."""

    def __init__(self, app: FastAPI, ip: str, user_agent: str) -> None:
        self._origin = (app, ip, user_agent)
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(ip, 1234)),
            base_url=ORIGIN,
            headers={"User-Agent": user_agent},
        )

    @property
    def sid(self) -> str | None:
        return self.http.cookies.get(SESSION_COOKIE)

    @property
    def csrf(self) -> str:
        return self.http.cookies.get(CSRF_COOKIE) or ""

    async def get(self, path: str) -> httpx.Response:
        return await self.http.get(f"/api/v1{path}")

    async def send(
        self,
        method: str,
        path: str,
        json: object = None,
        *,
        headers: dict[str, str | None] | None = None,
    ) -> httpx.Response:
        merged: dict[str, str | None] = {
            "Origin": ORIGIN,
            "Sec-Fetch-Site": "same-origin",
            CSRF_HEADER: self.csrf,
            **(headers or {}),
        }
        present = {key: value for key, value in merged.items() if value is not None}
        return await self.http.request(method, f"/api/v1{path}", json=json, headers=present)

    async def upload(
        self, path: str, name: str, content: bytes, form: dict[str, str] | None = None
    ) -> httpx.Response:
        headers = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin", CSRF_HEADER: self.csrf}
        files = {"upload": (name, content)}
        return await self.http.post(f"/api/v1{path}", files=files, data=form, headers=headers)

    async def post(self, path: str, json: object = None) -> httpx.Response:
        return await self.send("POST", path, json)

    def clone(self) -> Browser:
        """Same cookies in a second jar (a parallel request or a stolen cookie)."""
        twin = Browser(*self._origin)
        twin.http.cookies.update(self.http.cookies)
        return twin


def error_code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


@pytest.fixture
async def world(
    tmp_path: Path, clock: FrozenClock, log_stream: io.StringIO
) -> AsyncIterator[World]:
    pepper = tmp_path / "pepper"
    pepper.write_bytes(secrets.token_bytes(32))
    store = MemoryAuthStore(clock)
    app = create_app(
        settings=Settings(env="test", kdf_test_params=True, pepper_file=pepper),
        clock=clock,
        log_stream=log_stream,
        key_store=MemoryKeyStore(),
        auth_store=store,
    )
    keys = app.state.key_manager.keys
    assert isinstance(keys, KeyService)
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    auth = app.state.auth
    assert isinstance(auth, AuthService)
    result = World(app, auth, store, clock, password=secrets.token_urlsafe(18))

    async def record(seconds: float) -> None:
        result.slept.append(seconds)

    auth.pad.sleep = record
    yield result
    keys.lock()


Login = Callable[..., Awaitable[Browser]]


@pytest.fixture
async def ready(world: World) -> World:
    """The owner with a finished setup: password changed, TOTP enabled."""
    await world.add_user(ready=True)
    browser = world.browser(ip="203.0.113.200")
    step = await browser.post("/auth/login", {"email": EMAIL, "password": world.password})
    await browser.post("/auth/login/totp", {"token": step.json()["token"]})
    enrolled = await browser.post("/auth/totp/enroll")
    world.totp_secret = enrolled.json()["secret"]
    done = await browser.post(
        "/auth/totp/verify", {"first_code": world.code(-1), "second_code": world.code()}
    )
    assert done.status_code == 200
    await browser.post("/auth/logout")
    world.clock.advance(60)
    world.store.audit_rows.clear()
    world.slept.clear()
    return world


@pytest.fixture
def login(ready: World) -> Login:
    """Log in with both factors; the clock moves on so the next code is fresh."""

    async def run(browser: Browser | None = None) -> Browser:
        active = browser or ready.browser()
        step = await active.post("/auth/login", {"email": EMAIL, "password": ready.password})
        assert step.status_code == 200
        body = {"token": step.json()["token"], "code": ready.code()}
        reply = await active.post("/auth/login/totp", body)
        assert reply.status_code == 200
        ready.clock.advance(30)
        return active

    return run
