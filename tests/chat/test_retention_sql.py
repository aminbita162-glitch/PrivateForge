"""Retention on a real PostgreSQL (Phase 15 D5): old rows go, both chains stay valid.

Run by `scripts/net.sh db` with PF_CHAT_TEST_DB (see chat_env.py). Time is a manual clock.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.cli.main import build_parser, cmd_retention
from app.core.clock import FrozenClock
from app.db.auditlog import SqlAuditLog
from app.db.egressaudit import SqlEgressAudit
from app.db.models import metadata
from app.db.retention import AUDIT_AGE, EGRESS_AGE, SqlCleaner, SqlRetention
from app.db.uuid7 import new_id
from app.services.audit import Action, AuditEvent
from app.services.privacy.attestation import EgressRecord, EgressStatus
from chat_env import Env, running_env

NOW = datetime(2026, 6, 15, 12, tzinfo=UTC)
ZERO = {"egress_audit": 0, "audit_log": 0, "usage_ledger": 0, "sessions": 0}


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        await running.as_owner("TRUNCATE audit_log, audit_checkpoints")
        yield running
        await running.as_owner("TRUNCATE audit_checkpoints")


def record(where: uuid.UUID) -> EgressRecord:
    return EgressRecord(
        conversation_id=where,
        provider="mock",
        model_id="synthetic-model",
        sensitivity="SENSITIVE",
        redaction_counts={},
        payload_sha256=b"d" * 32,
        status=EgressStatus.ALLOWED,
        ruleset_hash=b"r" * 32,
    )


class Chains:
    """Both chains with rows of a chosen age."""

    def __init__(self, env: Env, where: uuid.UUID) -> None:
        keys = env.app.state.key_manager.keys
        self.clock = FrozenClock(NOW)
        self.audit = SqlAuditLog(env.engine, self.clock)
        self.egress = SqlEgressAudit(env.engine, self.clock, keys)
        self._engine = env.engine
        self._keys = keys
        self._where = where

    async def add(self, age: timedelta) -> None:
        past = FrozenClock(NOW - age)
        await SqlAuditLog(self._engine, past).append(AuditEvent(Action.LOGIN_SUCCESS))
        await SqlEgressAudit(self._engine, past, self._keys).append(record(self._where))

    async def intact(self) -> tuple[bool, bool]:
        return (await self.audit.verify()).ok, (await self.egress.verify()).ok


async def chains_of(env: Env) -> Chains:
    view = await env.chat.conversations.create(
        (await env.user()).id, title=None, sensitivity="SENSITIVE", profile_id=None
    )
    return Chains(env, view.row.id)


async def count(env: Env, table: str) -> object:
    query = select(func.count()).select_from(metadata.tables[table])
    async with env.owner.connect() as conn:
        return (await conn.execute(query)).scalar()


async def test_the_chains_stay_valid_from_their_checkpoints(env: Env) -> None:
    chains = await chains_of(env)
    for days in (500, 401, 200, 91, 89, 1):
        await chains.add(timedelta(days=days))
    retention = SqlRetention(env.owner, chains.clock)
    planned = await retention.run(dry_run=True)
    assert planned == {**ZERO, "egress_audit": 4, "audit_log": 2}
    assert (await count(env, "egress_audit"), await count(env, "audit_checkpoints")) == (6, 0)

    assert await retention.run(dry_run=False) == planned
    assert await count(env, "audit_checkpoints") == 2
    # The retention itself is the newest row of the audit log.
    assert (await count(env, "egress_audit"), await count(env, "audit_log")) == (2, 5)
    assert await chains.intact() == (True, True)
    assert (await chains.audit.verify()).from_checkpoint
    newest = "SELECT action || ' ' || target FROM audit_log ORDER BY id DESC LIMIT 1"
    target = "egress_audit:4,audit_log:2,usage_ledger:0,sessions:0"
    assert await env.scalar(newest) == f"retention.applied {target}"

    # A second run finds nothing and leaves no trace.
    assert await retention.run(dry_run=False) == ZERO
    assert await count(env, "audit_checkpoints") == 2
    await chains.add(timedelta())
    assert await chains.intact() == (True, True)


async def test_a_chain_can_lose_all_of_its_rows_and_go_on(env: Env) -> None:
    chains = await chains_of(env)
    await chains.add(AUDIT_AGE + timedelta(days=1))
    counts = await SqlRetention(env.owner, chains.clock).run(dry_run=False)
    assert (counts["egress_audit"], counts["audit_log"]) == (1, 1)
    await chains.add(timedelta())
    assert await chains.intact() == (True, True)


async def test_a_changed_row_after_the_checkpoint_still_shows(env: Env) -> None:
    chains = await chains_of(env)
    for age in (EGRESS_AGE + timedelta(days=1), timedelta(days=2), timedelta(days=1)):
        await chains.add(age)
    await SqlRetention(env.owner, chains.clock).run(dry_run=False)
    await env.as_owner("DELETE FROM egress_audit WHERE id = (SELECT min(id) FROM egress_audit)")
    assert await chains.intact() == (True, False)


async def test_verifications_during_the_retention_never_see_a_broken_chain(env: Env) -> None:
    chains = await chains_of(env)
    for days in range(120, 80, -1):
        await chains.add(timedelta(days=days))
    done = asyncio.Event()

    async def watch() -> list[tuple[bool, bool]]:
        seen = [await chains.intact()]
        while not done.is_set():
            seen.append(await chains.intact())
        return seen

    async def shorten() -> None:
        try:
            for day in range(20):
                clock = FrozenClock(NOW + timedelta(days=day))
                await SqlRetention(env.owner, clock).run(dry_run=False)
        finally:
            done.set()

    seen, _ = await asyncio.gather(watch(), shorten())
    assert set(seen) == {(True, True)}


async def test_the_application_role_cannot_delete_audit_rows(env: Env) -> None:
    await (await chains_of(env)).add(AUDIT_AGE * 2)
    with pytest.raises(DBAPIError, match="permission denied"):
        await SqlRetention(env.engine, FrozenClock(NOW)).run(dry_run=False)
    assert await count(env, "egress_audit") == 1


async def test_usage_and_sessions_have_their_own_age(env: Env) -> None:
    user = (await env.user()).id
    async with env.owner.begin() as conn:
        for ts in (datetime(2024, 5, 31, 23, tzinfo=UTC), datetime(2024, 6, 1, tzinfo=UTC)):
            await conn.execute(
                text(
                    "INSERT INTO usage_ledger (user_id, ts, tokens_in, tokens_out, cost_usd)"
                    " VALUES (:user, :ts, 1, 1, 0)"
                ),
                {"user": user, "ts": ts},
            )
        # Hours since the idle limit, the absolute limit and the revocation.
        for idle, absolute, revoked in (
            (8 * 24, 0, None),
            (0, 0, 8 * 24),
            (6 * 24, 0, None),
            (-1, -1, None),
        ):
            await conn.execute(
                text(
                    "INSERT INTO sessions (id, user_id, token_hash, csrf_seed, last_seen_at,"
                    " idle_expires_at, abs_expires_at, revoked_at)"
                    " VALUES (:id, :user, :hash, 'x', :now, :idle, :absolute, :revoked)"
                ),
                {
                    "id": new_id(),
                    "user": user,
                    "hash": uuid.uuid4().bytes,
                    "now": NOW,
                    "idle": NOW - timedelta(hours=idle),
                    "absolute": NOW - timedelta(hours=absolute),
                    "revoked": None if revoked is None else NOW - timedelta(hours=revoked),
                },
            )
    counts = await SqlRetention(env.owner, FrozenClock(NOW)).run(dry_run=False)
    assert counts == {**ZERO, "usage_ledger": 1, "sessions": 2}
    assert (await count(env, "usage_ledger"), await count(env, "sessions")) == (1, 2)


async def test_the_worker_removes_finished_parts_and_old_keys(env: Env) -> None:
    user = (await env.user()).id
    view = await env.chat.conversations.create(
        user, title=None, sensitivity="SENSITIVE", profile_id=None
    )
    rows = (("COMPLETED", 61), ("COMPLETED", 59), ("STREAMING", None), ("FAILED", 61))
    async with env.owner.begin() as conn:
        for index, (status, minutes) in enumerate(rows):
            message = new_id()
            await conn.execute(
                text(
                    "INSERT INTO messages (id, conversation_id, branch_index, role, content_enc,"
                    " key_version, status, completed_at)"
                    " VALUES (:id, :where, :index, 'assistant', 'x', 1, :status, :done)"
                ),
                {
                    "id": message,
                    "where": view.row.id,
                    "index": index,
                    "status": status,
                    "done": None if minutes is None else NOW - timedelta(minutes=minutes),
                },
            )
            await conn.execute(
                text("INSERT INTO message_chunks VALUES (:id, 1, 'x'), (:id, 2, 'x')"),
                {"id": message},
            )
        for hours in (-1, 1):
            await conn.execute(
                text(
                    "INSERT INTO idempotency_keys (user_id, key, request_hash, expires_at)"
                    " VALUES (:user, :key, 'x', :end)"
                ),
                {"user": user, "key": uuid.uuid4().hex, "end": NOW + timedelta(hours=hours)},
            )
    removed = await SqlCleaner(env.engine).clean(NOW)
    assert removed == {"message_chunks": 4, "idempotency_keys": 1}
    assert (await count(env, "message_chunks"), await count(env, "messages")) == (4, 4)


async def test_the_command_on_the_database(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    chains = await chains_of(env)
    # The command uses the real clock, so the rows are old enough for any date from now on.
    await chains.add(timedelta(days=1000))
    arguments = build_parser().parse_args(["retention", "run"])
    assert await cmd_retention(arguments, env.settings) == 0
    assert "deleted 1 of egress_audit, 1 of audit_log" in capsys.readouterr().out
    await chains.add(timedelta(days=900))
    await env.as_owner("UPDATE egress_audit SET payload_sha256 = 'other'")
    assert await cmd_retention(arguments, env.settings) == 1
    assert await count(env, "egress_audit") == 1
