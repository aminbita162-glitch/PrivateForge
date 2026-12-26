"""Dual control and the global purge on a real PostgreSQL (Phase 16 D5).

Run by `scripts/net.sh db` with PF_CHAT_TEST_DB (see chat_env.py).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from app.cli.main import build_parser, cmd_keys
from app.cli.recovery import cmd_operations
from app.core.errors import ApiError
from app.db.models import metadata
from app.db.operationstore import SqlOperationStore
from app.services.chat.service import SendRequest
from app.services.files.vault import Vault
from app.services.operations.minisign import PublicKey
from app.services.operations.model import (
    COOLDOWN,
    PHRASES,
    Kind,
    NoParams,
    OperationRecord,
    State,
)
from app.services.operations.service import DualControl
from chat_env import Env, running_env

PURGE = PHRASES[Kind.GLOBAL_PURGE]
NONE = NoParams()


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        # Nothing is uploaded with libmagic here: the test container does not have it.
        files = running.app.state.files
        vault = Vault(tmp_path / "files", running.app.state.key_manager.keys)
        files._parts = replace(files._parts, vault=vault, detector=lambda _: "text/plain")
        yield running


def control_of(env: Env) -> DualControl:
    control = env.app.state.operations
    assert isinstance(control, DualControl)
    return control


async def with_key(env: Env) -> tuple[uuid.UUID, Ed25519PrivateKey]:
    user, key = (await env.user()).id, Ed25519PrivateKey.generate()
    public = PublicKey(b"12345678", key.public_key().public_bytes_raw())
    await control_of(env).settings.set_offline_key(user, public.text)
    return user, key


def signed(key: Ed25519PrivateKey, message: bytes) -> str:
    value = key.sign(hashlib.blake2b(message).digest())
    first = base64.b64encode(b"ED12345678" + value).decode()
    second = base64.b64encode(key.sign(value + b"x")).decode()
    return f"untrusted comment: x\n{first}\ntrusted comment: x\n{second}\n"


async def age(env: Env, row: OperationRecord) -> OperationRecord:
    """The cooldown is over: only the owner of the schema can turn the clock."""
    sql = "UPDATE pending_operations SET executes_at = now() - interval '1 minute'"
    await env.as_owner(sql)
    found = await control_of(env).store.operation(row.id)
    assert found is not None
    return found


async def test_an_authorization_has_one_winner(env: Env) -> None:
    user, key = await with_key(env)
    control = control_of(env)
    requests = [control.request(user, Kind.GLOBAL_PURGE, NONE, PURGE) for _ in range(4)]
    results = await asyncio.gather(*requests, return_exceptions=True)
    [row] = [item for item in results if isinstance(item, OperationRecord)]
    assert row.executes_at - row.requested_at == COOLDOWN
    with pytest.raises(ApiError):
        await control.authorize(row.id, NONE, signed(key, row.message), user)
    row = await age(env, row)
    await control.authorize(row.id, NONE, signed(key, row.message), user)
    claims = [control.claim(row.id, Kind.GLOBAL_PURGE, NONE, actor=user) for _ in range(4)]
    results = await asyncio.gather(*claims, return_exceptions=True)
    assert sum(isinstance(item, OperationRecord) for item in results) == 1
    actions = (
        "SELECT string_agg(action, ' ' ORDER BY id) FROM audit_log WHERE action LIKE 'operation%'"
    )
    assert await env.scalar(actions) == (
        "operation.requested operation.authorized operation.executed"
    )


async def test_a_forged_row_is_not_claimed(env: Env) -> None:
    user, _ = await with_key(env)
    control = control_of(env)
    row = await control.request(user, Kind.GLOBAL_PURGE, NONE, PURGE)
    await env.as_owner("UPDATE pending_operations SET state = 'AUTHORIZED', executes_at = now()")
    with pytest.raises(ApiError) as caught:
        await control.claim(row.id, Kind.GLOBAL_PURGE, NONE)
    assert caught.value.code == "SIGNATURE_INVALID"


async def test_old_operations_expire(env: Env) -> None:
    user, _ = await with_key(env)
    store = SqlOperationStore(env.engine, env.app.state.clock)
    row = await control_of(env).request(user, Kind.TOTP_DISABLE, NONE, PHRASES[Kind.TOTP_DISABLE])
    old = "UPDATE pending_operations SET executes_at = now() - interval '7 days 1 minute'"
    await env.as_owner(old)
    assert [item.state for item in await control_of(env).all()] == [State.EXPIRED]
    event_count = "SELECT count(*) FROM audit_log WHERE action = 'operation.expired'"
    assert await env.scalar(event_count) == 1
    assert (await store.operation(row.id)) is not None
    assert row.expires_at - row.executes_at == timedelta(days=7)


async def test_the_global_purge_leaves_nothing_readable(env: Env) -> None:
    user, other = (await env.user()).id, (await env.user()).id
    for owner in (user, other):
        view = await env.chat.conversations.create(
            owner, title="Falcon", sensitivity=None, profile_id=None
        )
        request = SendRequest(key=f"key-{uuid.uuid4()}", content="hello")
        source = await env.chat.send(owner, view.row.id, request)
        async for _ in source.frames():
            pass
        source.close()
        await env.app.state.memory.create(owner, "likes tea")
        await env.app.state.projects.create(owner, {"name": "Plan"})
        await env.app.state.projects.add_document(owner, None, "a.txt", b"document text")
    purger = env.app.state.content_purger
    await env.chat.purge_everything(lambda: purger.purge(user, user))
    for table in ("conversations", "files", "documents", "projects", "memory_items"):
        async with env.owner.connect() as conn:
            query = select(metadata.tables[table].c.user_id)
            assert list((await conn.execute(query)).scalars()) == [other], table
    # Keys and messages went by cascade, the bytes wait for the worker.
    assert await env.scalar("SELECT count(DISTINCT conversation_id) FROM conversation_keys") == 1
    assert await env.scalar("SELECT count(*) FROM object_purge_queue") == 1
    assert await env.scalar("SELECT count(*) FROM audit_log WHERE action = 'content.purged'") == 1


async def test_pfctl_break_glass_and_the_kek_rotation(
    env: Env, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real wiring: no operation, no rotation; break-glass leaves its row in the audit log."""
    await env.user()
    parser = build_parser()

    async def operations(*argv: str) -> tuple[int, list[str]]:
        code = await cmd_operations(parser.parse_args(["operations", *argv]), env.settings)
        return code, capsys.readouterr().out.splitlines()

    new_kek = tmp_path / "new-kek"
    new_kek.write_bytes(os.urandom(32))

    async def rotate(*argv: str) -> tuple[int, str]:
        full = ["keys", "rotate-kek", "--new-keyfile", str(new_kek), *argv]
        code = await cmd_keys(parser.parse_args(full), env.settings)
        return code, capsys.readouterr().out

    code, out = await rotate()
    assert (code, "--operation is required" in out) == (1, True)
    code, out = await rotate("--operation", str(uuid.uuid4()))
    assert (code, "NOT_FOUND" in out) == (1, True)
    phrase = PHRASES[Kind.KEK_ROTATION]
    argv = ("break-glass", "--kind", "kek_rotation", "--confirm", phrase)
    code, lines = await operations(*argv)
    assert code == 0
    code, out = await rotate("--operation", lines[-1])
    assert (code, "re-wrapped" in out) == (0, True)
    # The old key file opens nothing any more.
    code, lines = await operations("list")
    assert (code, "WrongKekError" in lines[-1]) == (1, True)
    query = (
        "SELECT count(*) FROM audit_log WHERE action IN ('break_glass.used', 'keys.kek_rotated')"
    )
    assert await env.scalar(query) == 2


async def test_pfctl_policy_params(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    await env.user()
    params = json.dumps({"keep_daily": 3, "keep_weekly": 1, "keep_monthly": 1})
    parser = build_parser()

    async def run(*argv: str) -> tuple[int, str]:
        code = await cmd_operations(parser.parse_args(["operations", *argv]), env.settings)
        return code, capsys.readouterr().out.strip().splitlines()[-1]

    kind = ("--kind", "backup_policy", "--params", params)
    phrase = PHRASES[Kind.BACKUP_POLICY]
    code, operation = await run("break-glass", *kind, "--confirm", phrase)
    assert code == 0
    assert (await run("check", *kind, "--id", operation))[0] == 1
    assert (await run("claim", *kind, "--id", operation))[0] == 0
    assert (await run("check", *kind, "--id", operation))[0] == 0
