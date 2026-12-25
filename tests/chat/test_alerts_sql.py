"""Events of the alert rules on a real PostgreSQL (Phase 15 D3). Run by `scripts/net.sh db`."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.core.clock import FrozenClock
from app.db.alertfacts import SqlAlertFacts
from app.db.auditlog import SqlAuditLog
from app.db.uuid7 import new_id
from app.services.audit import Action, AuditEvent
from app.services.observability.alerts import Events
from chat_env import Env, running_env

NOW = datetime(2026, 6, 15, 12, tzinfo=UTC)


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        await running.as_owner("TRUNCATE audit_log")
        yield running


async def test_events_are_counted_within_the_hour(env: Env) -> None:
    user = (await env.user()).id
    view = await env.chat.conversations.create(
        user, title=None, sensitivity="SENSITIVE", profile_id=None
    )
    for minutes in (61, 59, 5):
        clock = FrozenClock(NOW - timedelta(minutes=minutes))
        log = SqlAuditLog(env.engine, clock)
        for action in (
            Action.LOGIN_FAILURE,
            Action.REAUTH_FAILURE,
            Action.LOCKOUT,
            Action.POLICY_VIOLATION,
            Action.KEYS_UNLOCKED,
            Action.LOGIN_SUCCESS,
        ):
            await log.append(AuditEvent(action))
        async with env.engine.begin() as conn:
            for index, code in enumerate(("PROVIDER_AUTH", "PROVIDER_TIMEOUT")):
                await conn.execute(
                    text(
                        "INSERT INTO messages (id, conversation_id, branch_index, role,"
                        " content_enc, key_version, status, error_code, completed_at)"
                        " VALUES (:id, :where, :branch, 'assistant', 'x', 1, 'FAILED', :code, :at)"
                    ),
                    {
                        "id": new_id(),
                        "where": view.row.id,
                        "branch": 2 * minutes + index,
                        "code": code,
                        "at": clock.now(),
                    },
                )
    facts = SqlAlertFacts(env.engine)
    expected = Events(
        login_failures=4, lockouts=2, policy_violations=2, provider_auth_errors=2, unlocks=1
    )
    assert await facts.events(NOW, NOW - timedelta(minutes=10)) == expected
    assert (await facts.events(NOW, None)).unlocks == 0
