"""Auth and audit on a real PostgreSQL (Phase 6 D1-D3, D5).

Run by `scripts/net.sh db` against the scratch database PF_AUTH_TEST_DB (migrated by
`pfctl migrate`). Every test starts from empty tables, truncated as pf_owner; nothing here
touches the `pf` database. All data is synthetic (R-069).
"""

from __future__ import annotations

import asyncio
import io
import os
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli.main import build_parser, cmd_admin
from app.core.clock import FrozenClock
from app.core.config import Settings
from app.core.logging import configure_logging
from app.db.auditlog import SqlAuditLog
from app.db.authstore import SqlAuthStore
from app.db.engine import MIGRATION_USER, create_db_engine
from app.db.uuid7 import new_id
from app.main import create_app
from app.services.audit import Action, AuditEvent
from app.services.auth import totp
from app.services.auth.passwords import Hasher
from app.services.auth.service import AuthService
from app.services.auth.store import PreauthRecord, UserRecord

ORIGIN = "https://pf.test"
EMAIL = "Owner@test.invalid"
_WIPE = (
    "TRUNCATE users, recovery_codes, sessions, preauth_tokens, auth_throttle,"
    " key_registry, audit_log, audit_checkpoints CASCADE"
)


@dataclass
class Db:
    settings: Settings
    app: AsyncEngine
    owner: AsyncEngine
    clock: FrozenClock
    kek: bytes

    @property
    def store(self) -> SqlAuthStore:
        return SqlAuthStore(self.app, self.clock)

    @property
    def audit(self) -> SqlAuditLog:
        return SqlAuditLog(self.app, self.clock)

    async def actions(self) -> list[str]:
        async with self.app.connect() as conn:
            rows = await conn.execute(text("SELECT action FROM audit_log ORDER BY id"))
            return [str(row[0]) for row in rows]

    async def as_owner(self, sql: str, **params: object) -> None:
        async with self.owner.begin() as conn:
            await conn.execute(text(sql), params)


@pytest_asyncio.fixture
async def db(tmp_path: Path) -> AsyncIterator[Db]:
    name = os.environ.get("PF_AUTH_TEST_DB")
    if name is None:
        pytest.fail("tests/auth needs PF_AUTH_TEST_DB (run via scripts/net.sh db)")
    # Logging is process-wide: never keep the captured stream of an earlier test.
    configure_logging(stream=io.StringIO())
    for file in ("pepper", "kek"):
        (tmp_path / file).write_bytes(secrets.token_bytes(32))
    settings = Settings(
        env="test",
        db_name=name,
        kdf_test_params=True,
        pepper_file=tmp_path / "pepper",
        kek_keyfile=tmp_path / "kek",
    )
    world = Db(
        settings=settings,
        app=create_db_engine(settings),
        owner=create_db_engine(settings, user=MIGRATION_USER),
        clock=FrozenClock(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), monotonic_start=100.0),
        kek=(tmp_path / "kek").read_bytes(),
    )
    await world.as_owner(_WIPE)
    yield world
    await world.as_owner(_WIPE)
    await world.app.dispose()
    await world.owner.dispose()


async def add_owner(db: Db, password: str) -> UserRecord:
    user = UserRecord(
        id=new_id(),
        email=EMAIL,
        password_hash=await Hasher(test_params=True).hash(password),
        must_change_password=False,
        totp_secret_enc=None,
        totp_enabled=False,
        totp_last_step=0,
        role="owner",
        is_active=True,
    )
    async with db.store.begin() as tx:
        assert await tx.owner_exists() is False
        await tx.insert_user(user)
        assert await tx.owner_exists() is True
    return user


class Client:
    """https client with cookies, Origin and the CSRF header."""

    def __init__(self, app: FastAPI, ip: str) -> None:
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(ip, 1)),
            base_url=ORIGIN,
            headers={"Origin": ORIGIN},
        )

    async def call(self, method: str, path: str, json: object = None) -> httpx.Response:
        headers = {"X-CSRF-Token": self.http.cookies.get("__Host-csrf") or ""}
        return await self.http.request(method, f"/api/v1/auth{path}", json=json, headers=headers)


async def no_wait(_seconds: float) -> None:
    return None


async def test_full_flow_on_the_database(db: Db) -> None:
    """Enroll, log in, rotate, re-authenticate, revoke, recover; the chain stays valid."""
    password = secrets.token_urlsafe(18)
    await add_owner(db, password)
    app = create_app(settings=db.settings, clock=db.clock)
    await app.state.key_manager.keys.initialize(db.kek)
    assert await app.state.key_manager.unlock_from_keyfile() is True
    auth = app.state.auth
    assert isinstance(auth, AuthService)
    auth.pad.sleep = no_wait
    credentials = {"email": EMAIL.lower(), "password": password}
    secret = ""

    async def enter(client: Client) -> int:
        step = await client.call("POST", "/login", credentials)
        body: dict[str, object] = {"token": step.json()["token"]}
        if step.json()["totp_required"]:
            body["code"] = totp.code_at(secret, totp.step_at(db.clock.now()))
        reply = await client.call("POST", "/login/totp", body)
        db.clock.advance(30)
        return reply.status_code

    first = Client(app, "203.0.113.1")
    assert await enter(first) == 200
    secret = (await first.call("POST", "/totp/enroll")).json()["secret"]
    step = totp.step_at(db.clock.now())
    pair = {"first_code": totp.code_at(secret, step - 1), "second_code": totp.code_at(secret, step)}
    verified = await first.call("POST", "/totp/verify", pair)
    codes = verified.json()["recovery_codes"]
    db.clock.advance(30)

    second = Client(app, "203.0.113.2")
    assert await enter(second) == 200
    wrong = await second.call("POST", "/login", {**credentials, "password": "wrong-value"})
    assert wrong.status_code == 401
    rows = (await second.call("GET", "/sessions")).json()["sessions"]
    target = next(f"/sessions/{row['id']}" for row in rows if not row["current"])
    assert (await second.call("DELETE", target)).status_code == 403
    before = second.http.cookies["__Host-sid"]
    reauth = {
        "password": password,
        "totp_code": totp.code_at(secret, totp.step_at(db.clock.now())),
        "scope": "revoke_other_session",
    }
    assert (await second.call("POST", "/reauth", reauth)).status_code == 200
    assert second.http.cookies["__Host-sid"] != before
    assert (await second.call("DELETE", target)).status_code == 204
    assert (await first.call("GET", "/me")).status_code == 401

    recovery = {**credentials, "recovery_code": codes[3]}
    assert (await second.call("POST", "/recovery/use", recovery)).status_code == 204
    assert (await second.call("GET", "/me")).status_code == 401
    app.state.key_manager.keys.lock()
    await app.state.db_engine.dispose()

    assert await db.actions() == [
        "keys.unlocked",
        "login.success",
        "totp.enabled",
        "login.success",
        "login.failure",
        "reauth.success",
        "session.revoked",
        "recovery.used",
        "session.revoked",
    ]
    report = await db.audit.verify()
    assert (report.ok, report.checked) == (True, 9)


async def test_single_use_values_have_one_winner(db: Db) -> None:
    user = await add_owner(db, "synthetic")
    now = db.clock.now()
    preauth = PreauthRecord(new_id(), user.id, b"h" * 32, b"i", b"u", now + timedelta(minutes=5))
    async with db.store.begin() as tx:
        await tx.insert_preauth(preauth)
        await tx.replace_recovery_codes(user.id, ["one", "two"])
        codes = await tx.unused_recovery_codes(user.id)
    assert [value for _, value in codes] == ["one", "two"]

    async def spend(kind: str) -> bool:
        async with db.store.begin() as tx:
            if kind == "preauth":
                return await tx.use_preauth(preauth.id, now)
            if kind == "code":
                return await tx.use_recovery_code(codes[0][0], now)
            return await tx.advance_totp(user.id, 1000)

    for kind in ("preauth", "code", "step"):
        results = await asyncio.gather(*(spend(kind) for _ in range(8)))
        assert sorted(results) == [False] * 7 + [True], kind


async def test_failures_are_counted_atomically(db: Db) -> None:
    now = db.clock.now()

    async def fail() -> int:
        async with db.store.begin() as tx:
            return await tx.add_failure("acct:x", now)

    assert sorted(await asyncio.gather(*(fail() for _ in range(12)))) == list(range(1, 13))
    until = now + timedelta(minutes=1)
    async with db.store.begin() as tx:
        assert await tx.locked_until(["acct:x", "ip:y"]) is None
        await tx.set_lock("acct:x", until)
        assert await tx.locked_until(["acct:x", "ip:y"]) == until
        await tx.clear_throttle(["acct:x"])
        assert await tx.locked_until(["acct:x"]) is None


async def test_a_failed_transaction_leaves_no_audit_row(db: Db) -> None:
    async def broken() -> None:
        async with db.store.begin() as tx:
            tx.audit(AuditEvent(Action.LOGIN_SUCCESS))
            raise LookupError

    with pytest.raises(LookupError):
        await broken()
    assert await db.actions() == []


async def test_concurrent_appends_keep_a_valid_chain(db: Db) -> None:
    """Stress: 80 parallel appends over two connection pools."""
    second = create_db_engine(db.settings)
    logs = (db.audit, SqlAuditLog(second, db.clock))
    event = AuditEvent(Action.LOGIN_FAILURE, target="password", ip_hash=b"i" * 32)
    await asyncio.gather(*(logs[index % 2].append(event) for index in range(80)))
    await second.dispose()
    report = await db.audit.verify()
    assert (report.ok, report.checked, report.from_checkpoint) == (True, 80, False)


async def append_many(db: Db, count: int) -> list[int]:
    for index in range(count):
        await db.audit.append(AuditEvent(Action.LOGIN_SUCCESS, target=f"t{index}"))
    async with db.app.connect() as conn:
        return [int(row[0]) for row in await conn.execute(text("SELECT id FROM audit_log"))]


async def test_tampering_is_detected(db: Db) -> None:
    ids = sorted(await append_many(db, 5))
    change = "UPDATE audit_log SET target = 'forged' WHERE id = :id"
    async with db.app.connect() as conn:
        with pytest.raises(DBAPIError, match="permission denied"):
            await conn.execute(text(change), {"id": ids[2]})
    assert (await db.audit.verify()).ok
    await db.as_owner(change, id=ids[2])
    report = await db.audit.verify()
    assert (report.broken_id, report.checked) == (ids[2], 2)


async def test_a_deleted_row_is_detected_unless_checkpointed(db: Db) -> None:
    ids = sorted(await append_many(db, 5))
    async with db.app.connect() as conn:
        query = text("SELECT row_hash FROM audit_log WHERE id = :id")
        head = (await conn.execute(query, {"id": ids[1]})).scalar_one()
    await db.as_owner("DELETE FROM audit_log WHERE id <= :id", id=ids[1])
    assert (await db.audit.verify()).broken_id == ids[2]
    await db.as_owner(
        "INSERT INTO audit_checkpoints (chain, last_deleted_id, chain_hash)"
        " VALUES ('audit_log', :id, :head)",
        id=ids[1],
        head=head,
    )
    report = await db.audit.verify()
    assert (report.ok, report.checked, report.from_checkpoint) == (True, 3, True)


async def test_the_chain_continues_from_a_checkpoint_when_all_rows_are_gone(db: Db) -> None:
    ids = sorted(await append_many(db, 2))
    await db.as_owner(
        "INSERT INTO audit_checkpoints (chain, last_deleted_id, chain_hash)"
        " SELECT 'audit_log', id, row_hash FROM audit_log WHERE id = :id",
        id=ids[-1],
    )
    await db.as_owner("DELETE FROM audit_log")
    await append_many(db, 1)
    report = await db.audit.verify()
    assert (report.ok, report.checked, report.from_checkpoint) == (True, 1, True)


async def test_pfctl_commands_on_the_database(db: Db, capsys: pytest.CaptureFixture[str]) -> None:
    """The real wiring of cmd_admin: terminal check, KEK proof, chain verification."""
    parser = build_parser()

    async def run(*argv: str) -> int:
        return await cmd_admin(parser.parse_args(argv), db.settings)

    assert await run("admin", "bootstrap", "--email", EMAIL) == 1
    assert "interactive terminal" in capsys.readouterr().out
    await add_owner(db, "synthetic")
    # No key registry yet: the KEK cannot be proven, so nothing is reset.
    assert await run("admin", "totp-reset", "--email", EMAIL) == 1
    app = create_app(settings=db.settings, clock=db.clock)
    await app.state.key_manager.keys.initialize(db.kek)
    await app.state.db_engine.dispose()
    assert await run("admin", "totp-reset", "--email", EMAIL) == 0
    assert await run("admin", "unlock-account", "--email", EMAIL.lower()) == 0
    assert await db.actions() == ["admin.totp_reset", "admin.unlock_account"]
    assert await run("audit", "verify") == 0
    await db.as_owner("UPDATE audit_log SET actor = :actor", actor=new_id())
    assert await run("audit", "verify") == 1
