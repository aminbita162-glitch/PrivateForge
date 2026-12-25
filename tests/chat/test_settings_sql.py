"""Settings, quota and usage reports on a real PostgreSQL (Phase 15 D4, D6).

Run by `scripts/net.sh db` with PF_CHAT_TEST_DB (see chat_env.py).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import get_args

import httpx
import pytest
import pytest_asyncio

from app.services.chat.service import SendRequest
from app.services.usage.budget import UsageRow
from app.services.usage.periods import Period, period_start
from app.services.usersettings import UserSettings, UserSettingsService, WatchItem
from chat_env import Env, running_env, serving

TERM = "Project Falcon"


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        yield running


def service(env: Env) -> UserSettingsService:
    found = env.app.state.user_settings
    assert isinstance(found, UserSettingsService)
    return found


async def test_the_watchlist_is_stored_encrypted_and_used_for_a_send(env: Env) -> None:
    user = (await env.user()).id
    assert await service(env).get(user) == UserSettings()
    for terms in (("other",), (TERM, "second")):
        settings = UserSettings(watchlist=tuple(WatchItem(text=term) for term in terms))
        await service(env).save(user, settings, env.chat.redactor)
    assert await service(env).get(user) == settings
    assert await env.scalar("SELECT count(*) FROM user_settings") == 1
    stored = await env.scalar("SELECT settings_enc FROM user_settings")
    assert isinstance(stored, bytes)
    assert TERM.encode() not in stored
    query = "SELECT count(*) FROM audit_log WHERE action = 'policy.change' AND actor = :user"
    assert await env.scalar(query, user=user) == 2

    view = await env.chat.conversations.create(user, title=None, sensitivity=None, profile_id=None)
    request = SendRequest(key=f"key-{uuid.uuid4()}", content=f"What is {TERM}?")
    source = await env.chat.send(user, view.row.id, request)
    async for _ in source.frames():
        pass
    source.close()
    mock = env.chat._parts.registry.mock
    assert mock is not None
    assert mock.payloads[-1].turns[-1].content == "What is <CUSTOM_1>?"


async def test_a_damaged_row_stops_the_send(env: Env) -> None:
    user = (await env.user()).id
    await service(env).save(user, UserSettings(), env.chat.redactor)
    other = await env.user()
    view = await env.chat.conversations.create(
        other.id, title=None, sensitivity="SENSITIVE", profile_id=None
    )
    # The value of another row does not open here.
    async with env.owner.begin() as conn:
        await conn.exec_driver_sql(
            "INSERT INTO user_settings SELECT $1, settings_enc FROM user_settings", (other.id,)
        )
    async with serving(env.app) as port:
        headers = await env.headers(other, port)
        headers["Idempotency-Key"] = f"key-{uuid.uuid4()}"
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            path = f"/api/v1/conversations/{view.row.id}/messages"
            reply = await client.post(path, json={"content": "hello"}, headers=headers)
    assert (reply.status_code, reply.json()["error"]["code"]) == (503, "REDACTOR_UNAVAILABLE")
    assert await env.scalar("SELECT count(*) FROM egress_audit") == 0


async def test_the_quota_is_shared_by_all_processes(env: Env) -> None:
    user = (await env.user()).id
    await env.budget.set_quota(user, Decimal("12.5"))
    await env.budget.set_quota(user, Decimal("7.25"))
    status = await env.budget.status()
    assert (status.limit_usd, status.quota_usd) == (Decimal(1000), Decimal("7.25"))
    assert {row.cap_usd for row in status.windows} == {
        Decimal("0.725"),
        Decimal("1.45"),
        Decimal("7.25"),
    }
    # A reset of the breaker and the start of a process leave it alone.
    await env.budget.reset(user)
    await env.budget.release_orphans()
    assert (await env.budget.status()).quota_usd == Decimal("7.25")
    await env.budget.set_quota(user, None)
    assert (await env.budget.status()).quota_usd is None


async def test_reports_agree_with_the_calendar(env: Env) -> None:
    user = (await env.user()).id
    profile = (await env.app.state.profiles.list())[0].id
    now = datetime.now(UTC)
    moments = [now, now - timedelta(days=1), now - timedelta(days=9), now - timedelta(days=500)]
    async with env.budget.store.begin() as tx:
        for ts in moments:
            await tx.insert_usage(UsageRow(user, ts, profile, 1, 2, Decimal("0.25")))
            await tx.insert_usage(UsageRow(uuid.uuid4(), ts, profile, 1, 2, Decimal("0.25")))
    periods: tuple[Period, ...] = get_args(Period)
    for period in periods:
        rows = await env.budget.report(user, period)
        expected = sorted({period_start(ts, period) for ts in moments[:3]})
        assert [row.start for row in rows] == expected
        assert sum(row.requests for row in rows) == 3
        assert sum(row.cost_usd for row in rows) == Decimal("0.75")
