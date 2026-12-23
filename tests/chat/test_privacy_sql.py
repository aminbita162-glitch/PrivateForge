"""Pseudonym map, egress attestation and the gateway on a real PostgreSQL (Phase 10 D9).

Run by `scripts/net.sh db` with PF_CHAT_TEST_DB (see chat_env.py).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import Delete, Update, delete, insert, update

from app.cli.main import build_parser, cmd_admin
from app.core.clock import SystemClock
from app.db.approvalstore import SqlApprovalStore
from app.db.egressaudit import SqlEgressAudit
from app.db.models import metadata
from app.db.pseudonymstore import SqlPseudonymStore
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.privacy.approvals import ApprovalService, ApprovalState, Binding
from app.services.privacy.attestation import EgressRecord, EgressStatus
from app.services.privacy.pseudonyms import PseudonymService
from app.services.router.policy import NeedsApprovalError
from chat_env import Env, running_env
from nightly_canary import dump_tables

MAIL = "sara@example.org"
TOKEN = "ghp_" + "a1B2" * 9
_EGRESS = metadata.tables["egress_audit"]
_CONVERSATIONS = metadata.tables["conversations"]


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        yield running


async def conversation(env: Env, user: uuid.UUID, title: str = "t") -> uuid.UUID:
    view = await env.chat.conversations.create(
        user, title=title, sensitivity="SENSITIVE", profile_id=None
    )
    return view.row.id


async def ask(env: Env, user: uuid.UUID, where: uuid.UUID, content: str) -> bytes:
    source = await env.chat.send(user, where, SendRequest(key=f"key-{new_id()}", content=content))
    try:
        return b"".join([frame async for frame in source.frames()])
    finally:
        source.close()


def egress(env: Env) -> SqlEgressAudit:
    reader = env.app.state.egress
    assert isinstance(reader, SqlEgressAudit)
    return reader


def record(where: uuid.UUID | None, digest: bytes = b"d" * 32) -> EgressRecord:
    return EgressRecord(
        conversation_id=where,
        provider="mock",
        model_id="synthetic-model",
        sensitivity="SENSITIVE",
        redaction_counts={"EMAIL": 1},
        payload_sha256=digest,
        status=EgressStatus.ALLOWED,
        ruleset_hash=b"r" * 32,
    )


async def tamper(env: Env, statement: Update | Delete) -> None:
    """Change rows as the table owner; the application role is not allowed to."""
    async with env.owner.begin() as conn:
        assert (await conn.execute(statement)).rowcount == 1


async def test_a_send_is_masked_attested_and_equal_to_its_preview(env: Env) -> None:
    user = (await env.user()).id
    where = await conversation(env, user, f"about {TOKEN}")
    raw = await ask(env, user, where, f"key {TOKEN}, mail {MAIL}")
    assert b"event: privacy.report" in raw
    assert TOKEN.encode() not in raw
    answer = (await env.chat.conversations.tree(user, where))[-1].row
    preview = await env.chat.preview(user, answer.id)
    mock = env.chat._parts.registry.mock
    assert mock is not None
    assert preview.payload is not None
    page = await egress(env).page(10)
    [entry] = page.entries
    assert page.report.ok
    assert (entry.verified, entry.status, entry.conversation_id) == (True, "ALLOWED", where)
    assert entry.payload_sha256 == mock.payloads[-1].sha256() == preview.payload.sha256()
    assert entry.redaction_counts is not None
    assert entry.redaction_counts["EMAIL"] == 1
    assert MAIL not in str(mock.payloads)
    replay = await env.chat.resume(user, answer.id, 0)
    assert b"".join([frame async for frame in replay.frames()]) == raw


async def test_no_table_holds_a_secret_or_a_readable_value(env: Env) -> None:
    user = (await env.user()).id
    where = await conversation(env, user, f"about {TOKEN}")
    await ask(env, user, where, f"key {TOKEN}, mail {MAIL}")
    dumps = await dump_tables(env)
    assert str(where) in dumps["egress_audit"]
    assert len(dumps["pseudonym_map"]) > len(str(where))
    for table, dump in dumps.items():
        for value in (TOKEN, MAIL):
            assert value not in dump, table
            assert value.encode().hex() not in dump.lower(), table


async def test_two_processes_never_share_a_placeholder(env: Env) -> None:
    where = await conversation(env, (await env.user()).id)
    keys = env.app.state.key_manager.keys
    # Separate services have separate locks, like separate processes.
    services = [PseudonymService(SqlPseudonymStore(env.engine), keys) for _ in range(3)]

    async def one(number: int) -> tuple[str, str]:
        value = f"person {number}"
        found, _ = await services[number % 3].apply(
            where, lambda book: book.placeholder("PERSON", value)
        )
        return found, value

    pairs = await asyncio.gather(*(one(number) for number in range(6)))
    book = await services[0].book(where)
    assert {found: book.original(found) for found, _ in pairs} == dict(pairs)
    assert len({found for found, _ in pairs}) == 6


async def test_parallel_sends_build_one_chain_and_tampering_shows(env: Env) -> None:
    where = await conversation(env, (await env.user()).id)
    log = egress(env)
    await asyncio.gather(*(log.append(record(where, bytes([n]) * 32)) for n in range(20)))
    report = await log.verify()
    assert (report.ok, report.checked) == (True, 20)
    for change in (
        {"payload_sha256": b"x" * 32},
        {"ts": datetime(2026, 1, 1, tzinfo=UTC)},
        {"sensitivity": "PUBLIC"},
        {"ruleset_hash": None},
    ):
        entry = (await log.page(20)).entries[10]
        await tamper(env, update(_EGRESS).where(_EGRESS.c.id == entry.id).values(change))
        page = await log.page(20)
        assert page.report.broken_id == entry.id, change
        assert [item.verified for item in page.entries].count(True) == page.report.checked
        await env.as_owner("TRUNCATE egress_audit")
        await asyncio.gather(*(log.append(record(where, bytes([n]) * 32)) for n in range(20)))
        assert (await log.verify()).ok


async def test_a_deleted_row_breaks_the_chain(env: Env) -> None:
    where = await conversation(env, (await env.user()).id)
    log = egress(env)
    for _ in range(3):
        await log.append(record(where))
    ids = [entry.id for entry in (await log.page(3)).entries]
    await tamper(env, delete(_EGRESS).where(_EGRESS.c.id == ids[1]))
    assert (await log.verify()).broken_id == ids[0]


async def test_purged_conversations_are_detached_not_broken(
    env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    where = await conversation(env, (await env.user()).id)
    log = SqlEgressAudit(env.engine, SystemClock(), env.app.state.key_manager.keys)
    await log.append(record(where))
    await tamper(env, delete(_CONVERSATIONS).where(_CONVERSATIONS.c.id == where))
    await log.append(record(await conversation(env, (await env.user()).id)))
    report = await log.verify()
    assert (report.ok, report.checked, report.detached) == (True, 1, 1)
    # pfctl opens the chain with the KEK of its own settings.
    args = build_parser().parse_args(["audit", "verify"])
    assert await cmd_admin(args, env.settings) == 0
    assert "egress_audit OK, 1 rows, 1 of purged" in capsys.readouterr().out


async def test_a_sensitivity_is_raised_once(env: Env) -> None:
    where = await conversation(env, (await env.user()).id)
    store = env.chat._store
    assert await store.raise_sensitivity(where, "SENSITIVE", "LOCAL_ONLY")
    assert not await store.raise_sensitivity(where, "SENSITIVE", "PUBLIC")
    assert await store.sensitivity(where) == "LOCAL_ONLY"


async def test_approvals_are_single_use_on_the_database(env: Env) -> None:
    user = (await env.user()).id
    where = await conversation(env, user)
    await ask(env, user, where, "hello")
    message = (await env.chat.conversations.tree(user, where))[0].row.id
    file_id, digest = new_id(), b"h" * 32
    async with env.engine.begin() as conn:
        await conn.execute(
            insert(metadata.tables["files"]).values(
                id=file_id,
                user_id=user,
                key_scope="conversation",
                conversation_id=where,
                object_key=str(file_id),
                sha256=digest,
                mime="image/png",
                size=1,
            )
        )
    approvals = ApprovalService(SqlApprovalStore(env.engine), SystemClock(), new_id)
    binding = Binding(message, file_id, digest)
    pending = await approvals.request(binding)
    with pytest.raises(NeedsApprovalError):
        await approvals.consume([binding])
    assert (await approvals.decide(pending.id, approve=True)).state is ApprovalState.APPROVED
    results = await asyncio.gather(
        *(approvals.consume([binding]) for _ in range(5)), return_exceptions=True
    )
    assert results.count(None) == 1
    assert all(isinstance(item, NeedsApprovalError) for item in results if item is not None)
    assert (await approvals.get(pending.id)).state is ApprovalState.CONSUMED
