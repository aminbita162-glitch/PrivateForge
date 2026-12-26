"""Streams: outcomes, cancel, resume, backpressure, limits (C6, A-ST1..A-ST4)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy.exc import OperationalError

from app.core.errors import ApiError
from app.db.uuid7 import new_id
from app.services.chat.events import PING, Replay
from app.services.chat.orchestrator import QUEUE_SIZE
from app.services.chat.states import Status
from app.services.providers.base import ErrorCode, StreamError, Usage
from app.services.providers.mock import LARGE_COUNT, MockScript
from tests.chat.conftest import (
    USER,
    Chat,
    ListProvider,
    Seen,
    deltas,
    parse,
    read_all,
    status_of,
    text_of,
)
from tests.timing import settle, until

REPLY = "This is a mock reply."


async def test_a_complete_answer(chat: Chat) -> None:
    conversation = await chat.conversation()
    events = await chat.ask(conversation)
    names = [event.name for event in events]
    assert names == ["message.start", *["token"] * 6, "usage", "message.end"]
    assert [event.seq for event in events] == list(range(1, 10))
    assert events[0].data == {"id": str(chat.answer().id), "status": "STREAMING"}
    assert events[-2].data == {"in": 12, "out": 6}
    assert (text_of(events), status_of(events)) == (REPLY, "COMPLETED")
    row = chat.answer()
    assert (row.status, row.error_code, chat.content(row)) == ("COMPLETED", None, REPLY)
    assert (row.tokens_in, row.tokens_out, row.cost_usd) == (12, 6, Decimal("0.00072"))
    assert [new for _, new in chat.store.history] == [
        Status.PRIVACY_CHECK,
        Status.QUEUED,
        Status.STREAMING,
        Status.COMPLETED,
    ]
    [usage] = chat.budget_store.ledger
    assert (usage.user_id, usage.cost_usd) == (USER, row.cost_usd)
    assert chat.idle()


async def test_mid_stream_error_is_partial(chat: Chat) -> None:
    chat.mock.script = MockScript.ERROR_MID_STREAM
    events = await chat.ask(await chat.conversation())
    assert status_of(events) == "PARTIAL"
    assert events[-2] == Seen(events[-2].seq, "error", {"code": "PROVIDER_5XX", "retriable": True})
    row = chat.answer()
    assert (row.status, chat.content(row), chat.mock.calls) == ("PARTIAL", "This is a ", 1)
    assert row.tokens_out == 4
    assert chat.idle()


async def test_errors_before_the_first_chunk_retry_twice_then_fail(chat: Chat) -> None:
    chat.mock.script = MockScript.ERROR_FIRST
    task = asyncio.create_task(chat.ask(await chat.conversation()))
    await chat.time.pass_time(3)
    events = await task
    assert [event.name for event in events] == ["message.start", "error", "message.end"]
    assert (status_of(events), chat.mock.calls) == ("FAILED", 3)
    assert [s for s in chat.time.slept if s in (0.5, 1.5)] == [0.5, 1.5]
    assert chat.budget_store.ledger == []
    assert chat.idle()


async def test_cancel_closes_the_upstream(chat: Chat) -> None:
    provider = chat.use(ListProvider(deltas("one ", "two"), hold=True))
    source = await chat.open(await chat.conversation())
    reader = asyncio.create_task(read_all(source))
    await until(lambda: provider.active == 1 and len(chat.store.message_rows) == 2)
    await settle()
    async with asyncio.timeout(2):
        status = await chat.service.cancel(USER, chat.answer().id)
    assert (status, provider.active) == (Status.CANCELLED, 0)
    events = await reader
    assert (status_of(events), text_of(events)) == ("CANCELLED", "one two")
    row = chat.answer()
    assert (chat.content(row), row.tokens_out) == ("one two", 3)
    assert chat.budget_store.ledger[0].cost_usd == row.cost_usd
    assert chat.idle()
    # A second cancel changes nothing.
    assert await chat.service.cancel(USER, row.id) is Status.CANCELLED


async def test_disconnect_cancels_unless_somebody_else_listens(chat: Chat) -> None:
    provider = chat.use(ListProvider(deltas("a"), hold=True))
    first = await chat.open(await chat.conversation())
    await settle()
    message = chat.answer().id
    second = await chat.service.resume(USER, message, 0)
    first.close()
    await settle()
    assert provider.active == 1
    second.close()
    await until(chat.idle)
    assert chat.answer().status == "CANCELLED"
    assert text_of(await read_all(await chat.service.resume(USER, message, 0))) == "a"


async def test_cancel_before_anything_was_sent(chat: Chat) -> None:
    source = await chat.open(await chat.conversation())
    source.close()
    await until(chat.idle)
    row = chat.answer()
    assert (row.status, row.tokens_in, chat.mock.calls) == ("CANCELLED", None, 0)


async def test_resume_a_running_stream(chat: Chat) -> None:
    provider = chat.use(ListProvider(deltas("a", "b", "c"), hold=True))
    source = await chat.open(await chat.conversation())
    await settle()
    late = await chat.service.resume(USER, chat.answer().id, 2)
    readers = [asyncio.create_task(read_all(item)) for item in (source, late)]
    await settle()
    await chat.service.cancel(USER, chat.answer().id)
    full, rest = await asyncio.gather(*readers)
    assert rest == full[2:]
    assert provider.active == 0


async def test_a_client_that_stops_reading_ends_the_stream(chat: Chat) -> None:
    chat.mock.script = MockScript.LARGE
    source = await chat.open(await chat.conversation())
    await until(lambda: chat.mock.active == 1)
    await chat.time.pass_time(14.5)
    assert chat.mock.active == 1
    await chat.time.pass_time(1)
    assert chat.mock.active == 0
    events = await read_all(source)
    assert events[-2].data == {"code": "CLIENT_SLOW", "retriable": False}
    assert (status_of(events), chat.answer().error_code) == ("PARTIAL", "CLIENT_SLOW")
    assert len([event for event in events if event.name == "token"]) == QUEUE_SIZE - 1
    assert chat.content(chat.answer()) == text_of(events)
    assert chat.idle()


async def test_a_slow_but_reading_client_gets_everything(chat: Chat) -> None:
    chat.mock.script = MockScript.LARGE
    source = await chat.open(await chat.conversation())
    frames, most = [], 0
    live = next(iter(chat.service._live.values()))
    async for frame in source.frames():
        frames.append(frame)
        most = max(most, live._behind())
        if len(frames) % 500 == 0:
            await chat.time.pass_time(14)
    source.close()
    events = parse(b"".join(frames))
    assert (status_of(events), most <= QUEUE_SIZE) == ("COMPLETED", True)
    assert len(events) == LARGE_COUNT + 3
    assert chat.content(chat.answer()) == text_of(events)


async def test_heartbeat_every_15_seconds(chat: Chat) -> None:
    chat.use(ListProvider(hold=True))
    source = await chat.open(await chat.conversation())
    frames: list[bytes] = []

    async def read() -> None:
        async for frame in source.frames():
            frames.append(frame)

    reader = asyncio.create_task(read())
    await chat.time.pass_time(46)
    assert frames[1:] == [PING] * 3
    await chat.service.cancel(USER, chat.answer().id)
    await reader


async def test_text_is_stored_after_250_ms_or_16_deltas(chat: Chat) -> None:
    chat.use(ListProvider(deltas(*"abc"), hold=True))
    source = await chat.open(await chat.conversation())
    await settle()
    assert chat.store.chunk_rows == {}
    await chat.time.pass_time(0.25)
    assert [seq for _, seq in chat.store.chunk_rows] == [4]
    source.close()
    await until(chat.idle)
    chat.use(ListProvider(deltas(*"x" * 16), hold=True))
    source = await chat.open(await chat.conversation())
    await settle()
    assert [seq for _, seq in chat.store.chunk_rows] == [4, 17]
    source.close()


async def test_one_stream_per_conversation(chat: Chat) -> None:
    chat.use(ListProvider(hold=True))
    conversation = await chat.conversation()
    await chat.open(conversation)
    with pytest.raises(ApiError) as caught:
        await chat.open(conversation)
    assert (caught.value.status_code, caught.value.code) == (409, "CONVERSATION_BUSY")
    assert chat.service.active_streams == 1


async def test_four_streams_in_total(chat: Chat) -> None:
    chat.use(ListProvider(hold=True))
    sources = [await chat.open(await chat.conversation(), f"q{n}") for n in range(4)]
    fifth = await chat.conversation()
    with pytest.raises(ApiError) as caught:
        await chat.open(fifth)
    assert (caught.value.status_code, caught.value.code) == (429, "TOO_MANY_STREAMS")
    assert caught.value.headers == {"Retry-After": "5"}
    sources[0].close()
    await until(lambda: chat.service.active_streams == 3)
    await chat.open(fifth)


async def test_a_failing_chunk_store_ends_the_stream(chat: Chat) -> None:
    chat.mock.script = MockScript.LARGE
    chat.store.chunk_error = OperationalError("x", {}, Exception())
    events = await chat.ask(await chat.conversation())
    assert events[-2].data["code"] == "STREAM_INTERRUPTED"
    assert (status_of(events), chat.answer().status) == ("PARTIAL", "PARTIAL")
    assert len(events) < LARGE_COUNT
    assert "stream.failed" in chat.logs.getvalue()
    assert chat.idle()


async def test_an_outcome_that_cannot_be_stored_is_settled_later(chat: Chat) -> None:
    """The database fails at the end: the client is told, the next request repairs the row."""
    conversation = await chat.conversation()
    chat.store.finish_error = OperationalError("x", {}, Exception())
    assert status_of(await chat.ask(conversation)) == "COMPLETED"
    lost = chat.answer()
    assert (lost.status, chat.idle()) == ("STREAMING", True)
    chat.store.finish_error = None
    await chat.ask(conversation, "again")
    row = chat.store.message_rows[lost.id]
    assert (row.status, row.error_code) == ("PARTIAL", "STREAM_INTERRUPTED")
    assert chat.content(row) == REPLY


async def test_keys_locked_during_a_stream(chat: Chat) -> None:
    provider = chat.use(ListProvider(deltas("a"), hold=True))
    source = await chat.open(await chat.conversation())
    await settle()
    chat.keys.lock()
    source.close()
    await until(lambda: chat.service.active_streams == 0)
    assert (provider.active, chat.store.locked) == (0, set())
    assert "KeysLockedError" in chat.logs.getvalue()


async def test_shutdown_keeps_the_text(chat: Chat) -> None:
    chat.use(ListProvider(deltas("kept"), hold=True))
    source = await chat.open(await chat.conversation())
    await settle()
    await chat.service.shutdown()
    assert status_of(await read_all(source)) == "PARTIAL"
    assert chat.content(chat.answer()) == "kept"


@pytest.mark.parametrize("state", ["CREATED", "PRIVACY_CHECK", "QUEUED", "STREAMING"])
async def test_an_orphan_of_a_crash_is_settled_on_resume(chat: Chat, state: str) -> None:
    await chat.ask(await chat.conversation())
    row = chat.answer()
    empty = await chat.service.vault.seal_content(
        await chat.service.vault.dek(row.conversation_id), row.id, ""
    )
    chat.store.message_rows[row.id] = replace(
        row, status=state, content_enc=empty, tokens_in=None, tokens_out=None
    )
    events = await read_all(await chat.service.resume(USER, row.id, 0))
    assert (text_of(events), status_of(events)) == (REPLY, "PARTIAL")
    assert events[-2].data["code"] == "STREAM_INTERRUPTED"


@pytest.mark.parametrize(
    ("state", "with_text", "expected"),
    [
        ("STREAMING", True, "PARTIAL"),
        ("STREAMING", False, "FAILED"),
        ("CREATED", False, "FAILED"),
        ("AWAITING_APPROVAL", False, "FAILED"),
        ("COMPLETED", True, "COMPLETED"),
    ],
)
async def test_the_start_finishes_what_a_crash_left_open(
    chat: Chat, state: str, with_text: bool, expected: str
) -> None:
    """CH-11: nobody has to open the conversation; the keys may come later than the start."""
    await chat.ask(await chat.conversation())
    row = chat.answer()
    chat.store.message_rows[row.id] = replace(row, status=state)
    if not with_text:
        chat.store.chunk_rows.clear()
    unlocked: list[bool] = []
    task = asyncio.create_task(
        chat.service.run_recovery(lambda: bool(unlocked), row.created_at + timedelta(seconds=1))
    )
    await chat.time.pass_time(20)
    assert chat.answer().status == state
    unlocked.append(True)
    await chat.time.pass_time(6)
    assert task.done()
    assert chat.answer().status == expected
    if expected == "PARTIAL":
        assert (chat.content(chat.answer()), chat.answer().error_code) == (
            REPLY,
            "STREAM_INTERRUPTED",
        )


async def test_the_recovery_waits_for_the_database_and_leaves_new_answers_alone(
    chat: Chat,
) -> None:
    await chat.ask(await chat.conversation())
    row = chat.answer()
    chat.store.message_rows[row.id] = replace(row, status="STREAMING")
    assert await chat.service.recover(row.created_at) == 0
    chat.store.finish_error = OSError("synthetic")
    started = row.created_at + timedelta(seconds=1)
    task = asyncio.create_task(chat.service.run_recovery(lambda: True, started))
    await chat.time.pass_time(12)
    assert not task.done()
    chat.store.finish_error = None
    await chat.time.pass_time(6)
    assert task.done()
    assert chat.answer().status == "PARTIAL"


async def test_replay_after_the_chunks_were_removed(chat: Chat) -> None:
    await chat.ask(await chat.conversation())
    chat.store.chunk_rows.clear()
    message = chat.answer().id
    replay = await chat.service.resume(USER, message, 0)
    assert isinstance(replay, Replay)
    assert text_of(await read_all(replay)) == REPLY
    with pytest.raises(ApiError) as caught:
        await chat.service.resume(USER, message, 3)
    assert (caught.value.status_code, caught.value.code) == (409, "RESUME_EXPIRED")


async def test_nothing_of_the_text_is_logged_or_stored_in_clear(chat: Chat) -> None:
    await chat.ask(await chat.conversation(), "a private question")
    stored = b"".join(value.blob for value in chat.store.chunk_rows.values())
    stored += b"".join(row.content_enc.blob for row in chat.store.message_rows.values())
    for secret in ("private question", "mock reply", "synthetic-model"):
        assert secret not in chat.logs.getvalue()
        assert secret.encode() not in stored


texts = st.lists(
    st.text(st.characters(exclude_categories=["Cs"]), min_size=1, max_size=8), max_size=40
)


@given(
    parts=texts,
    pauses=st.sets(st.integers(0, 40)),
    cut=st.integers(0, 50),
    end=st.sampled_from([None, StreamError(ErrorCode.PROVIDER_CONTENT), Usage(1, 2)]),
)
async def test_chunks_and_resume_rebuild_the_exact_text(
    chat: Chat, parts: list[str], pauses: set[int], cut: int, end: StreamError | Usage | None
) -> None:
    """Property (D5): stored chunks plus a resume at any event = the text, no gap, no repeat."""
    provided = [*deltas(*parts), *([] if end is None else [end])]
    chat.use(ListProvider(provided, pauses=pauses))
    # A new question each time: identical payloads would trip the loop breaker.
    task = asyncio.create_task(chat.ask(await chat.conversation(), str(new_id())))
    while not task.done():
        await chat.time.pass_time(0.5)
    events = await task
    assert text_of(events) == "".join(parts)
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    message = chat.answer()
    assert chat.content(message) == "".join(parts)
    seen = min(cut, len(events))
    rest = await read_all(await chat.service.resume(USER, message.id, seen))
    assert events[:seen] + rest == events
