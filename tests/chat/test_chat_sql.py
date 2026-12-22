"""Chat, budget and profiles on a real PostgreSQL and over real HTTP (Phase 7 D5).

Run by `scripts/net.sh db` with PF_CHAT_TEST_DB (see chat_env.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import QueuePool

from app.cli.main import build_parser, cmd_ops
from app.core.clock import SystemClock
from app.core.errors import ApiError
from app.db.budgetstore import SqlBudgetStore
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.chat.states import Status
from app.services.providers.base import DomainEvent, Done, Payload, TextDelta
from app.services.providers.mock import MockProvider
from app.services.providers.registry import ModelProfile
from app.services.usage.budget import BudgetRequest, BudgetService, Reservation, UsageRow
from chat_env import Env, running_env, serving

REPLY = "This is a mock reply."
_LOCKS = (
    "SELECT count(*) FROM pg_locks l JOIN pg_database d ON d.oid = l.database"
    " WHERE l.locktype = 'advisory' AND d.datname = current_database()"
)


class HoldingProvider(MockProvider):
    """One delta, then an open upstream until somebody closes it."""

    def __init__(self) -> None:
        super().__init__("test")

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        self.calls += 1
        self.active += 1
        try:
            yield TextDelta("held")
            await asyncio.Event().wait()
            yield Done()
        finally:
            self.active -= 1


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        yield running


def hold(env: Env) -> HoldingProvider:
    provider = HoldingProvider()
    env.chat._parts.registry.mock = provider
    return provider


async def eventually(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.005)


async def conversation(env: Env, user: uuid.UUID) -> uuid.UUID:
    view = await env.chat.conversations.create(
        user, title="t", sensitivity="SENSITIVE", profile_id=None
    )
    return view.row.id


async def ask(env: Env, user: uuid.UUID, where: uuid.UUID, content: str, key: str = "") -> bytes:
    request = SendRequest(key=key or f"key-{new_id()}", content=content)
    source = await env.chat.send(user, where, request)
    try:
        return b"".join([frame async for frame in source.frames()])
    finally:
        source.close()


def pool_in_use(env: Env) -> int:
    pool = env.engine.pool
    assert isinstance(pool, QueuePool)
    return pool.checkedout()


async def fast(env: Env) -> ModelProfile:
    profiles = await env.app.state.profiles.list()
    [profile] = [item for item in profiles if item.display_name == "Fast"]
    assert isinstance(profile, ModelProfile)
    return profile


async def test_an_exchange_is_stored_encrypted_and_replayed(env: Env) -> None:
    user = (await env.user()).id
    where = await conversation(env, user)
    first = await ask(env, user, where, "question one", key="k" * 16)
    assert await ask(env, user, where, "question one", key="k" * 16) == first
    await ask(env, user, where, "question two")
    tree = await env.chat.conversations.tree(user, where)
    assert [view.content for view in tree] == ["question one", REPLY, "question two", REPLY]
    assert [view.row.parent_id for view in tree[1:]] == [view.row.id for view in tree[:-1]]
    assert (await env.chat.conversations.get(user, where)).row.active_leaf_id == tree[-1].row.id
    replay = await env.chat.resume(user, tree[1].row.id, 0)
    assert b"".join([frame async for frame in replay.frames()]) == first
    hits = await env.chat.conversations.search(user, "QUESTION TWO")
    assert [hit.message_id for hit in hits] == [tree[2].row.id]
    clear = await env.scalar(
        "SELECT count(*) FROM messages WHERE position('question'::bytea IN content_enc) > 0"
    )
    assert clear == 0
    assert await env.scalar("SELECT count(*) FROM usage_ledger") == 2
    spent = await env.scalar("SELECT spent_usd FROM budget_state WHERE \"window\" = 'daily'")
    assert spent == Decimal("0.00144")
    assert await env.scalar("SELECT sum(reserved_usd) FROM budget_state") == 0
    [total] = await env.budget.month_totals(user)
    assert (total.requests, total.tokens_in, total.tokens_out) == (2, 24, 12)


async def test_parallel_duplicates_create_one_message(env: Env) -> None:
    user = (await env.user()).id
    where = await conversation(env, user)
    results = await asyncio.gather(*(ask(env, user, where, "x", key="d" * 20) for _ in range(6)))
    assert len(set(results)) == 1
    assert await env.scalar("SELECT count(*) FROM messages") == 2


async def test_the_conversation_lock_lives_as_long_as_the_stream(env: Env) -> None:
    provider = hold(env)
    user = (await env.user()).id
    where = await conversation(env, user)
    source = await env.chat.send(user, where, SendRequest(key="a" * 16, content="x"))
    await eventually(lambda: provider.active == 1)
    assert await env.scalar(_LOCKS) == 1
    with pytest.raises(ApiError) as caught:
        await env.chat.send(user, where, SendRequest(key="b" * 16, content="y"))
    assert caught.value.code == "CONVERSATION_BUSY"
    source.close()
    await eventually(lambda: env.chat.active_streams == 0)
    assert (provider.active, await env.scalar(_LOCKS), pool_in_use(env)) == (0, 0, 0)


async def test_a_lost_lock_connection_frees_the_conversation(env: Env) -> None:
    where = new_id()
    release = await env.chat._store.lock_conversation(where)
    assert release is not None
    assert await env.chat._store.lock_conversation(where) is None
    async with env.engine.connect() as conn:  # pf_app may end its own sessions
        await conn.execute(
            text(
                "SELECT pg_terminate_backend(l.pid) FROM pg_locks l JOIN pg_database d ON"
                " d.oid = l.database WHERE l.locktype = 'advisory'"
                " AND d.datname = current_database()"
            )
        )
    async with asyncio.timeout(5):
        while await env.scalar(_LOCKS):
            await asyncio.sleep(0.01)
    again = await env.chat._store.lock_conversation(where)
    assert again is not None
    await again()
    # The stream that lost its lock closes the dead connection and logs the error.
    with pytest.raises(DBAPIError):
        await release()


async def test_four_open_streams_leave_the_pool_free(env: Env) -> None:
    provider = hold(env)
    user = (await env.user()).id
    sources = []
    for number in range(4):
        request = SendRequest(key=f"key-of-the-stream-{number}", content=str(number))
        sources.append(await env.chat.send(user, await conversation(env, user), request))
    await eventually(lambda: provider.active == 4)
    await eventually(lambda: pool_in_use(env) == 0)
    fifth = await conversation(env, user)
    with pytest.raises(ApiError) as caught:
        await env.chat.send(user, fifth, SendRequest(key="e" * 16, content="x"))
    assert caught.value.status_code == 429
    for source in sources:
        source.close()
    await eventually(lambda: env.chat.active_streams == 0)
    assert (await env.scalar(_LOCKS), pool_in_use(env)) == (0, 0)


async def test_only_one_transition_wins(env: Env) -> None:
    user = (await env.user()).id
    await ask(env, user, await conversation(env, user), "x")
    message = await env.scalar("SELECT id FROM messages WHERE role = 'assistant'")
    assert isinstance(message, uuid.UUID)
    await env.as_owner("UPDATE messages SET status = 'STREAMING' WHERE role = 'assistant'")
    store = env.chat._store
    targets = (Status.COMPLETED, Status.CANCELLED, Status.PARTIAL)
    won = await asyncio.gather(
        *(store.compare_and_set(message, Status.STREAMING, target, {}) for target in targets)
    )
    assert sorted(won) == [False, False, True]


async def test_an_expired_key_can_be_used_again(env: Env) -> None:
    user = (await env.user()).id
    where = await conversation(env, user)
    await ask(env, user, where, "x", key="z" * 16)
    await env.as_owner("UPDATE idempotency_keys SET expires_at = now() - interval '1 second'")
    await ask(env, user, where, "y", key="z" * 16)
    assert await env.scalar("SELECT count(*) FROM messages") == 4
    assert await env.scalar("SELECT count(*) FROM idempotency_keys") == 1


async def test_two_processes_share_one_budget(env: Env) -> None:
    """Row locks: two services with their own memory never exceed the cap together."""
    clock = SystemClock()
    services = [
        BudgetService(SqlBudgetStore(env.engine, clock), clock, Decimal(10)) for _ in range(2)
    ]
    profile = await fast(env)
    # 0.1 USD each; the hourly cap is 1 USD.
    results = await asyncio.gather(
        *(
            services[number % 2].reserve(BudgetRequest(profile, 0, number.to_bytes(32)))
            for number in range(14)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(item, Reservation) for item in results) == 10
    assert sum(isinstance(item, ApiError) for item in results) == 4
    await services[0].release_orphans()
    assert await env.scalar("SELECT max(reserved_usd) FROM budget_state") == 0


async def test_burn_rate_trip_is_shared_audited_and_reset_by_pfctl(
    env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = SystemClock()
    budget = BudgetService(SqlBudgetStore(env.engine, clock), clock, Decimal(1))
    profile = await fast(env)
    usage = UsageRow(new_id(), clock.now(), profile.id, 1, 1, Decimal("0.09"))
    await budget.settle(None, usage)
    old = clock.now() - timedelta(minutes=16)
    await budget.settle(None, UsageRow(usage.user_id, old, profile.id, 1, 1, Decimal(5)))
    assert (await env.budget.status()).trips == ["burn_rate"]
    with pytest.raises(ApiError) as caught:
        await env.budget.reserve(BudgetRequest(profile, 1, b"h" * 32))
    assert caught.value.code == "BUDGET_CIRCUIT_OPEN"
    parser = build_parser()
    assert await cmd_ops(parser.parse_args(["budget", "status"]), env.settings) == 0
    assert "circuit: OPEN (burn_rate)" in capsys.readouterr().out
    assert await cmd_ops(parser.parse_args(["budget", "reset"]), env.settings) == 0
    assert await env.budget.reserve(BudgetRequest(profile, 1, b"h" * 32)) is not None
    async with env.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT action FROM audit_log WHERE action LIKE 'budget.%' ORDER BY id")
        )
        assert [row[0] for row in rows] == ["budget.tripped", "budget.reset"]


async def test_pfctl_models(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    parser = build_parser()

    async def run(*argv: str) -> int:
        return await cmd_ops(parser.parse_args(["models", *argv]), env.settings)

    assert await run("enable", "--profile", "Standard") == 1
    options = "--model-id m --api-flavor chat_completions --context-window 9000"
    limits = "--max-output-tokens 100 --price-in 0.00000125 --price-out 0.00001"
    assert await run("set", "--profile", "Standard", *options.split(), *limits.split()) == 0
    assert await run("enable", "--profile", "Standard") == 0
    assert await run("list") == 0
    assert "Standard: enabled provider=openai model=m" in capsys.readouterr().out
    assert await env.scalar("SELECT count(*) FROM audit_log WHERE action = 'policy.change'") == 2


async def test_http_stream_and_disconnect(env: Env) -> None:
    """Chunks arrive one by one over HTTP; closing the connection cancels within 2 s."""
    provider = hold(env)
    user = await env.user()
    where = await conversation(env, user.id)
    async with serving(env.app) as port:
        headers = await env.headers(user, port)
        base = f"http://127.0.0.1:{port}/api/v1"
        async with httpx.AsyncClient(headers=headers, trust_env=False) as client:
            async with client.stream(
                "POST",
                f"{base}/conversations/{where}/messages",
                json={"content": "x"},
                headers={"Idempotency-Key": "h" * 16},
            ) as reply:
                assert reply.status_code == 200
                async for line in reply.aiter_lines():
                    if line.startswith("data: ") and "delta" in line:
                        assert json.loads(line[6:]) == {"delta": "held"}
                        break
                assert provider.active == 1
            async with asyncio.timeout(2):
                while provider.active or env.chat.active_streams:
                    await asyncio.sleep(0.005)
            tree = (await client.get(f"{base}/conversations/{where}/tree")).json()
            assert [row["status"] for row in tree["messages"]] == ["COMPLETED", "CANCELLED"]
            assert tree["messages"][1]["content"] == "held"
            health = (await client.get(f"{base}/admin/health")).json()
    assert (health["checks"]["db_tls"], health["checks"]["kek"]) == ("ok", "ok")
    assert health["external_providers"] == "locked"
    assert (await env.scalar(_LOCKS), pool_in_use(env)) == (0, 0)
