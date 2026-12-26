"""pfctl admin and audit commands (Phase 6 D2, D3) and audited key events."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import pytest

from app.cli.admin import AdminContext, AdminError, run_admin_command
from app.cli.keys import KeyContext, run_key_command
from app.cli.main import build_parser
from app.core.clock import FrozenClock
from app.core.config import Settings
from app.core.crypto.keys import read_keyfile
from app.core.crypto.registry import KeyService, WrongKekError
from app.core.crypto.unlock import KeyManager
from app.db.uuid7 import new_id
from app.services.audit import Action, AuditEvent, ChainReport
from app.services.auth.passwords import Hasher
from app.services.auth.tokens import Fingerprinter
from app.services.privacy.attestation import EgressReport
from tests.auth.conftest import EMAIL, Login, World
from tests.auth.fakes import MemoryAuthStore
from tests.core.crypto.fakes import MemoryKeyStore


@dataclass
class Console:
    """An admin context with recorded output."""

    ctx: AdminContext
    store: MemoryAuthStore
    lines: list[str] = field(default_factory=list)

    async def run(self, *argv: str) -> int:
        return await run_admin_command(build_parser().parse_args(argv), self.ctx)


@dataclass
class FixedVerifier:
    report: ChainReport

    async def verify(self) -> ChainReport:
        return self.report


def console(store: MemoryAuthStore, clock: FrozenClock, pepper: Path) -> Console:
    lines: list[str] = []

    async def prove() -> None:
        return None

    ctx = AdminContext(
        settings=Settings(env="test", kdf_test_params=True, pepper_file=pepper),
        store=store,
        audit=FixedVerifier(ChainReport(3, None, from_checkpoint=False)),
        egress=intact,
        clock=clock,
        prove_kek=prove,
        out=lines.append,
        is_terminal=lambda: True,
    )
    return Console(ctx, store, lines)


@pytest.fixture
def admin(tmp_path: Path, clock: FrozenClock) -> Console:
    pepper = tmp_path / "cli-pepper"
    pepper.write_bytes(secrets.token_bytes(32))
    return console(MemoryAuthStore(clock), clock, pepper)


async def test_bootstrap_creates_one_owner(admin: Console) -> None:
    assert await admin.run("admin", "bootstrap", "--email", EMAIL) == 0
    user = next(iter(admin.store.tables.users.values()))
    assert (user.role, user.must_change_password, user.totp_enabled) == ("owner", True, False)
    one_time = admin.lines[-1]
    assert len(one_time) == 24
    assert await Hasher(test_params=True).verify(user.password_hash, one_time)
    assert admin.store.actions() == ["admin.bootstrap"]
    assert admin.store.audit_rows[0][0].target == str(user.id)

    assert await admin.run("admin", "bootstrap", "--email", "second@test.invalid") == 1
    assert "already exists" in admin.lines[-1]
    assert len(admin.store.tables.users) == 1


async def test_bootstrap_needs_a_terminal_and_a_valid_address(admin: Console) -> None:
    assert await admin.run("admin", "bootstrap", "--email", "not-an-address") == 1
    admin.ctx.is_terminal = lambda: False
    assert await admin.run("admin", "bootstrap", "--email", EMAIL) == 1
    assert "interactive terminal" in admin.lines[-1]
    assert not admin.store.tables.users


async def test_totp_reset(ready: World, login: Login, tmp_path: Path) -> None:
    browser = await login()
    active = console(ready.store, ready.clock, tmp_path / "pepper")
    assert await active.run("admin", "totp-reset", "--email", EMAIL, "--dry-run") == 0
    assert "would disable TOTP and revoke 1 sessions" in active.lines[-1]
    assert ready.user().totp_enabled is True
    assert await active.run("admin", "totp-reset", "--email", EMAIL) == 0
    assert (ready.user().totp_enabled, ready.user().totp_secret_enc) == (False, None)
    assert not ready.store.tables.codes
    assert (await browser.get("/auth/me")).status_code == 401
    assert ready.store.actions()[-2:] == ["admin.totp_reset", "session.revoked"]


@pytest.mark.parametrize("error", [WrongKekError(), AdminError("PF_KEK_KEYFILE is not set")])
async def test_totp_reset_needs_the_kek(ready: World, tmp_path: Path, error: Exception) -> None:
    active = console(ready.store, ready.clock, tmp_path / "pepper")

    async def refuse() -> None:
        raise error

    active.ctx.prove_kek = refuse
    assert await active.run("admin", "totp-reset", "--email", EMAIL) == 1
    assert "FAILED" in active.lines[-1]
    assert ready.user().totp_enabled is True


async def test_unlock_account_uses_the_key_of_the_backend(ready: World, tmp_path: Path) -> None:
    pepper = tmp_path / "pepper"
    key = Fingerprinter(pepper.read_bytes()).account_key(EMAIL)
    async with ready.store.begin() as tx:
        await tx.add_failure(key, ready.clock.now())
        await tx.set_lock(key, ready.clock.now() + timedelta(hours=1))
    body = {"email": EMAIL, "password": ready.password}
    assert (await ready.browser().post("/auth/login", body)).status_code == 429
    active = console(ready.store, ready.clock, pepper)
    assert await active.run("admin", "unlock-account", "--email", EMAIL.upper()) == 0
    assert (await ready.browser().post("/auth/login", body)).status_code == 200
    assert "admin.unlock_account" in ready.store.actions()


async def test_unknown_accounts_and_missing_pepper(admin: Console, tmp_path: Path) -> None:
    for name in ("totp-reset", "unlock-account"):
        assert await admin.run("admin", name, "--email", EMAIL) == 1
        assert "no such account" in admin.lines[-1]
    admin.ctx.settings = Settings(env="test", pepper_file=tmp_path / "absent")
    assert await admin.run("admin", "unlock-account", "--email", EMAIL) == 1
    assert "pepper" in admin.lines[-1]


async def intact() -> EgressReport:
    return EgressReport(2, 1, None)


async def broken() -> EgressReport:
    return EgressReport(4, 0, 5)


async def test_audit_verify_includes_the_egress_chain(admin: Console) -> None:
    assert await admin.run("audit", "verify") == 0
    assert admin.lines[-1].endswith("egress_audit OK, 2 rows, 1 of purged conversations")
    admin.ctx.egress = broken
    assert await admin.run("audit", "verify") == 1
    assert "egress_audit FAILED at row 5" in admin.lines[-1]


async def test_audit_verify_exit_codes(admin: Console) -> None:
    assert await admin.run("audit", "verify") == 0
    assert "OK, 3 rows from the first row" in admin.lines[-2]
    admin.ctx.audit = FixedVerifier(ChainReport(2, 7, from_checkpoint=True))
    assert await admin.run("audit", "verify") == 1
    assert "FAILED at row 7" in admin.lines[-1]


@dataclass
class Recorder:
    events: list[AuditEvent] = field(default_factory=list)

    async def append(self, event: AuditEvent) -> None:
        self.events.append(event)


async def allow(_keys: KeyService, _operation: uuid.UUID) -> None:
    """Dual control has its own tests."""


async def test_key_changes_are_audited(tmp_path: Path) -> None:
    keyfile, new_keyfile = tmp_path / "kek", tmp_path / "kek2"
    for path in (keyfile, new_keyfile):
        path.write_bytes(secrets.token_bytes(32))
    sink = Recorder()
    ctx = KeyContext(
        settings=Settings(env="test", kek_keyfile=keyfile),
        store=MemoryKeyStore(),
        engine=None,
        out=lambda _line: None,
        audit=sink,
        claim=allow,
    )
    for argv in (
        ["init-keys", "--dry-run"],
        ["init-keys"],
        ["keys", "rotate-kek", "--dry-run"],
        ["keys", "rotate-kek", "--new-keyfile", str(new_keyfile), "--operation", str(new_id())],
    ):
        assert await run_key_command(build_parser().parse_args(argv), ctx) == 0
    assert [(e.action, e.target) for e in sink.events] == [
        (Action.KEYS_INITIALIZED, "registry"),
        (Action.KEYS_KEK_ROTATED, "kek:2"),
    ]


async def test_unlock_is_audited_or_undone(tmp_path: Path) -> None:
    keyfile = tmp_path / "kek"
    keyfile.write_bytes(secrets.token_bytes(32))
    keys = KeyService(MemoryKeyStore())
    await keys.initialize(bytes(read_keyfile(keyfile)))
    manager = KeyManager(keys, Settings(env="test", kek_keyfile=keyfile))
    sink = Recorder()

    async def record() -> None:
        await sink.append(AuditEvent(Action.KEYS_UNLOCKED))

    async def fail() -> None:
        raise OSError

    manager.on_unlocked = fail
    assert await manager.unlock_from_keyfile() is False
    assert not manager.is_unlocked()
    manager.on_unlocked = record
    assert await manager.unlock_from_keyfile() is True
    assert [event.action for event in sink.events] == [Action.KEYS_UNLOCKED]
