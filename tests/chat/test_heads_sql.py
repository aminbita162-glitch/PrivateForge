"""The external digest against a real PostgreSQL (ADR-023, Phase 16 D6 and D8).

Everything here is invisible to the chains themselves, or would be explained by a checkpoint.
Run by `scripts/net.sh db` with PF_CHAT_TEST_DB (see chat_env.py).
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio

from app.core.clock import FrozenClock
from app.db.auditheads import SqlHeads
from app.db.auditlog import SqlAuditLog
from app.db.egressaudit import SqlEgressAudit
from app.db.retention import AUDIT_AGE, EGRESS_AGE, SqlRetention
from app.services.audit import CHAIN_AUDIT_LOG, Action, AuditEvent
from app.services.heads import Heads, compare, parse
from app.services.privacy.attestation import CHAIN_EGRESS, EgressRecord, EgressStatus
from chat_env import Env, running_env

NOW = datetime(2026, 6, 15, 12, tzinfo=UTC)
AGES = {CHAIN_AUDIT_LOG: AUDIT_AGE, CHAIN_EGRESS: EGRESS_AGE}
_CUT = "DELETE FROM {0} WHERE id = (SELECT max(id) FROM {0})"


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        await running.as_owner("TRUNCATE audit_log, audit_checkpoints")
        yield running
        await running.as_owner("TRUNCATE audit_checkpoints")


class Host:
    """The digest of the host, one line for every day on which `day` was called."""

    def __init__(self, env: Env) -> None:
        self._env = env
        self._keys = env.app.state.key_manager.keys
        self.clock = FrozenClock(NOW)
        self.lines: list[str] = []

    @property
    def heads(self) -> SqlHeads:
        return SqlHeads(self._env.engine, self.clock)

    async def day(self, ago: timedelta) -> None:
        clock, engine = FrozenClock(NOW - ago), self._env.engine
        await SqlAuditLog(engine, clock).append(AuditEvent(Action.LOGIN_SUCCESS))
        view = await self._env.chat.conversations.create(
            (await self._env.user()).id, title=None, sensitivity="SENSITIVE", profile_id=None
        )
        record = EgressRecord(
            conversation_id=view.row.id,
            provider="mock",
            model_id="synthetic-model",
            sensitivity="SENSITIVE",
            redaction_counts={},
            payload_sha256=b"d" * 32,
            status=EgressStatus.ALLOWED,
            ruleset_hash=b"r" * 32,
        )
        await SqlEgressAudit(engine, clock, self._keys).append(record)
        self.lines.append((await SqlHeads(engine, clock).heads()).model_dump_json())

    async def chains(self) -> tuple[bool, bool]:
        engine = self._env.engine
        audit = await SqlAuditLog(engine, self.clock).verify()
        return audit.ok, (await SqlEgressAudit(engine, self.clock, self._keys).verify()).ok

    async def problem(self) -> str | None:
        return await compare(self.heads, parse("\n".join(self.lines)), NOW, AGES)


async def host_of(env: Env, days: Sequence[int]) -> Host:
    host = Host(env)
    for ago in days:
        await host.day(timedelta(days=ago))
    return host


async def test_an_empty_database_has_empty_heads(env: Env) -> None:
    heads = await SqlHeads(env.engine, FrozenClock(NOW)).heads()
    assert heads == Heads(at=NOW, audit_log=None, egress_audit=None)


@pytest.mark.parametrize("chain", [CHAIN_AUDIT_LOG, CHAIN_EGRESS])
async def test_a_chain_without_its_newest_row(env: Env, chain: str) -> None:
    host = await host_of(env, (3, 2, 1))
    assert await host.problem() is None
    await env.as_owner(_CUT.format(chain))
    assert await host.chains() == (True, True)
    assert "is missing" in str(await host.problem())
    # A new row does not hide it: ids are never used twice.
    host.lines, known = [], host.lines
    await host.day(timedelta())
    host.lines = known
    assert "is missing" in str(await host.problem())


async def test_a_history_that_was_written_again(env: Env) -> None:
    host = await host_of(env, (3, 2, 1))
    ids = [line.audit_log.id for line in parse("\n".join(host.lines)) if line.audit_log]
    await env.as_owner(
        "DELETE FROM audit_log", f"ALTER SEQUENCE audit_log_id_seq RESTART WITH {ids[0]}"
    )
    log = SqlAuditLog(env.engine, FrozenClock(NOW - timedelta(days=2)))
    for _ in range(ids[-1] - ids[0] + 1):
        await log.append(AuditEvent(Action.LOGIN_SUCCESS))
    assert await host.chains() == (True, True)
    assert await host.problem() == f"audit_log row {ids[0]} was altered"


async def test_retention_is_no_tampering_but_a_forged_checkpoint_is(env: Env) -> None:
    host = await host_of(env, (500, 91, 2))
    counts = await SqlRetention(env.owner, host.clock).run(dry_run=False)
    assert (counts["audit_log"], counts["egress_audit"]) == (1, 2)
    assert await host.problem() is None
    await env.as_owner(
        "INSERT INTO audit_checkpoints (chain, last_deleted_id, chain_hash)"
        " SELECT 'egress_audit', id, attestation FROM egress_audit ORDER BY id DESC LIMIT 1",
        "DELETE FROM egress_audit",
    )
    assert await host.chains() == (True, True)
    assert "egress_audit row" in str(await host.problem())
