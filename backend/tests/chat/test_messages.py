"""Idempotency, branching, context, budget and conversations (C6, D2, D3, D5)."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from decimal import Decimal

import pytest

from app.core.crypto.columns import ColumnRef, EncryptedText
from app.core.errors import ApiError
from app.db.uuid7 import new_id
from app.services.chat.context import TokenCounter, build_context, input_budget
from app.services.chat.store import SealedText
from app.services.chat.tree import path_to
from app.services.providers.base import Turn
from app.services.providers.mock import MockScript
from tests.chat.conftest import (
    USER,
    Chat,
    ListProvider,
    SendOptions,
    at,
    read_all,
    status_of,
    text_of,
)
from tests.timing import settle, until
from tests.usage.fakes import FAST, LOCAL

KEY = "k" * 16


async def refusal(work: object) -> tuple[int, str]:
    assert asyncio.iscoroutine(work)
    with pytest.raises(ApiError) as caught:
        await work
    return caught.value.status_code, caught.value.code


# -- idempotency -----------------------------------------------------------------


async def test_same_key_same_request_returns_the_same_message(chat: Chat) -> None:
    conversation = await chat.conversation()
    first = await chat.ask(conversation, key=KEY)
    assert await chat.ask(conversation, key=KEY) == first
    assert (len(chat.store.message_rows), chat.mock.calls) == (2, 1)


@pytest.mark.parametrize(
    ("content", "change"),
    [
        ("other", {}),
        ("hello", {"parent": at(None)}),
        ("hello", {"model_profile_id": FAST.id}),
        ("hello", {"regenerate": True}),
    ],
)
async def test_same_key_other_request_conflicts(
    chat: Chat, content: str, change: SendOptions
) -> None:
    conversation = await chat.conversation()
    await chat.ask(conversation, key=KEY)
    change["key"] = KEY
    work = chat.open(conversation, content, **change)
    assert await refusal(work) == (409, "IDEMPOTENCY_CONFLICT")


async def test_parallel_duplicates_create_one_message(chat: Chat) -> None:
    conversation = await chat.conversation()
    results = await asyncio.gather(*(chat.ask(conversation, key=KEY) for _ in range(8)))
    assert all(result == results[0] for result in results)
    assert (len(chat.store.message_rows), chat.mock.calls) == (2, 1)


async def test_a_key_is_free_after_24_hours_and_after_a_refusal(chat: Chat) -> None:
    conversation = await chat.conversation()
    chat.profiles.change(FAST, is_enabled=False)
    assert await refusal(chat.open(conversation, key=KEY)) == (503, "MODEL_DISABLED")
    chat.profiles.change(FAST)
    await chat.ask(conversation, key=KEY)
    chat.time.advance(24 * 3600)
    await chat.ask(conversation, key=KEY)
    assert len(chat.store.message_rows) == 4


async def test_a_duplicate_of_a_purged_message(chat: Chat) -> None:
    conversation = await chat.conversation()
    await chat.ask(conversation, key=KEY)
    record = chat.store.keys[USER, KEY]
    chat.store.keys[USER, KEY] = replace(record, response_message_id=None)
    assert await refusal(chat.open(conversation, key=KEY)) == (404, "NOT_FOUND")


async def test_usage_is_counted_once_when_a_send_is_replayed(chat: Chat) -> None:
    usage: list[tuple[int, int]] = []

    def record(tokens_in: int, tokens_out: int) -> None:
        usage.append((tokens_in, tokens_out))

    conversation = await chat.conversation()
    await chat.ask(conversation, key=KEY, record_usage=record)
    answer = chat.answer()
    await chat.ask(conversation, key=KEY, record_usage=record)
    assert usage == [(answer.tokens_in, answer.tokens_out)]
    assert answer.tokens_in is not None
    assert answer.tokens_in > 0


async def test_restore_reloads_saved_branch_without_generating(chat: Chat) -> None:
    conversation = await chat.conversation()
    await chat.ask(conversation, "Keep this branch")
    first = chat.answer()
    chat.time.advance(1)
    await chat.ask(conversation, "Later prompt")
    second = chat.answer()
    conversations = chat.service.conversations
    points = await conversations.recent_recovery_points(USER, 1)
    assert [point.id for point in points] == [second.id]
    other = uuid.UUID(int=78)
    assert await conversations.recent_recovery_points(other, 10) == []
    for user_id, point_id in [(other, first.id), (USER, uuid.uuid4())]:
        restore = conversations.restore_recovery_point(user_id, point_id)
        assert await refusal(restore) == (404, "NOT_FOUND")

    await conversations.restore_recovery_point(USER, first.id)
    assert chat.store.rows[conversation].active_leaf_id == first.id
    rows = chat.store.message_rows
    assert [chat.content(row) for row in path_to(list(rows.values()), first)] == [
        "Keep this branch",
        chat.content(first),
    ]
    assert (len(rows), chat.mock.calls) == (4, 2)

    await conversations.delete(USER, conversation)
    assert await conversations.recent_recovery_points(USER, 10) == []
    assert await refusal(conversations.restore_recovery_point(USER, first.id)) == (404, "NOT_FOUND")


# -- tree ------------------------------------------------------------------------


async def test_edit_and_regenerate_keep_the_tree_intact(chat: Chat) -> None:
    conversation = await chat.conversation()
    await chat.ask(conversation, "q1")
    first = chat.answer()
    await chat.ask(conversation, "q2")
    second = chat.answer()
    # Edit q2: a sibling below the first answer. Edit q1: a second root.
    await chat.ask(conversation, "q2 edited", parent=at(first.id))
    edited = chat.answer()
    await chat.ask(conversation, "q1 edited", parent=at(None))
    root = chat.answer()
    # Another answer to q2, addressed by its answer and by the question itself.
    await chat.ask(conversation, "", regenerate=True, parent=at(second.id))
    again = chat.answer()
    await chat.ask(conversation, "", regenerate=True, parent=at(second.parent_id))
    third = chat.answer()
    assert (second.branch_index, again.branch_index, third.branch_index) == (0, 1, 2)
    assert second.parent_id == again.parent_id == third.parent_id
    rows = chat.store.message_rows
    assert chat.store.rows[conversation].active_leaf_id == third.id

    def texts(leaf: uuid.UUID) -> list[str]:
        path = path_to(list(rows.values()), rows[leaf])
        return [chat.content(row) for row in path if row.role == "user"]

    assert texts(third.id) == ["q1", "q2"]
    assert texts(edited.id) == ["q1", "q2 edited"]
    assert texts(root.id) == ["q1 edited"]
    places = [(row.parent_id, row.branch_index) for row in rows.values()]
    assert len(places) == len(set(places)) == 10
    for row in rows.values():
        parent = None if row.parent_id is None else rows[row.parent_id]
        assert (parent.role if parent else "assistant") != row.role
    # The provider saw exactly the branch.
    assert [turn.content for turn in chat.mock.payloads[3].turns] == ["q1 edited"]
    assert [turn.role for turn in chat.mock.payloads[4].turns] == ["user", "assistant", "user"]


async def test_regenerate_at_the_active_leaf(chat: Chat) -> None:
    conversation = await chat.conversation()
    assert await refusal(chat.open(conversation, "", regenerate=True)) == (409, "INVALID_PARENT")
    await chat.ask(conversation)
    await chat.ask(conversation, "", regenerate=True)
    assert chat.answer().branch_index == 1


async def test_invalid_parents(chat: Chat) -> None:
    conversation, other = await chat.conversation(), await chat.conversation()
    await chat.ask(conversation)
    foreign = chat.answer()
    assert await refusal(chat.open(other, parent=at(foreign.id))) == (404, "PARENT_NOT_FOUND")
    work = chat.open(conversation, parent=at(foreign.parent_id))
    assert await refusal(work) == (409, "INVALID_PARENT")
    assert await refusal(chat.open(uuid.uuid4())) == (404, "NOT_FOUND")
    assert chat.idle()


# -- profile, route, context ---------------------------------------------------------


async def test_local_only_never_reaches_the_other_provider(chat: Chat) -> None:
    conversation = await chat.conversation("LOCAL_ONLY")
    events = await chat.ask(conversation)
    assert [event.data["code"] for event in events if event.name == "error"] == [
        "PROVIDER_UNAVAILABLE"
    ]
    assert chat.mock.calls == 0
    events = await chat.ask(conversation, model_profile_id=LOCAL.id)
    assert events[-2].data == {"code": "PROVIDER_UNAVAILABLE", "retriable": False}
    assert (status_of(events), chat.mock.calls) == ("FAILED", 0)


async def test_active_profile_matches_the_chat_default(chat: Chat) -> None:
    active = await chat.service.active_profile(USER)
    assert active is not None
    assert active.id == FAST.id
    chat.profiles.change(FAST, is_enabled=False)
    assert await chat.service.active_profile(USER) is None


async def test_unknown_profiles(chat: Chat) -> None:
    conversation = await chat.conversation()
    work = chat.open(conversation, model_profile_id=uuid.uuid4())
    assert await refusal(work) == (422, "MODEL_UNKNOWN")
    del chat.profiles.rows[FAST.id]
    assert await refusal(chat.open(conversation)) == (422, "MODEL_UNKNOWN")


async def test_instructions_come_first(chat: Chat) -> None:
    prompt = new_id()
    ref = ColumnRef("system_prompts", "content_enc", prompt, chat.keys.active_global())
    sealed = await EncryptedText.seal(chat.keys, ref, "be brief")
    chat.store.texts = [SealedText("system_prompts", "content_enc", prompt, sealed)]
    await chat.ask(await chat.conversation(), "q")
    assert chat.mock.payloads[0].turns == (Turn("system", "be brief"), Turn("user", "q"))


def test_input_budget() -> None:
    """context_window - max_output - 10 % margin."""
    assert input_budget(10_000, 1000) == 8000


def test_the_window_keeps_the_newest_turns() -> None:
    counter = TokenCounter()
    history = [Turn("assistant" if n % 2 else "user", f"{n}" * 30) for n in range(9)]
    # Every turn costs 14 tokens; the preamble costs 5.
    context = build_context(["sys", ""], history, 5 + 14 * 4, counter)
    assert [turn.content[0] for turn in context.turns] == ["s", "6", "7", "8"]
    assert context.tokens == 5 + 14 * 3
    assert len(build_context(["sys"], history, 10_000, counter).turns) == 10
    with pytest.raises(ApiError) as caught:
        build_context(["sys"], history, 18, counter)
    assert (caught.value.status_code, caught.value.code) == (413, "CONTEXT_TOO_LARGE")


def test_token_counting_falls_back() -> None:
    class Broken:
        def count(self, text: str) -> int:
            raise ValueError(text)

    class Exact:
        def count(self, text: str) -> int:
            return 1

    assert [TokenCounter().count(text) for text in ("", "a", "abc", "abcd")] == [0, 1, 1, 2]
    assert TokenCounter(Broken()).count("abcd") == 2
    assert TokenCounter(Exact()).count("abcd") == 1


async def test_a_question_larger_than_the_context(chat: Chat) -> None:
    conversation = await chat.conversation()
    assert await refusal(chat.open(conversation, "x" * 30_000)) == (413, "CONTEXT_TOO_LARGE")
    assert (chat.store.message_rows, chat.idle()) == ({}, True)


async def test_failed_answers_are_not_sent_again(chat: Chat) -> None:
    conversation = await chat.conversation()
    chat.mock.script = MockScript.ERROR_FIRST
    task = asyncio.create_task(chat.ask(conversation, "q1"))
    await chat.time.pass_time(3)
    await task
    chat.mock.script = MockScript.PLAIN
    await chat.ask(conversation, "q2")
    assert [turn.content for turn in chat.mock.payloads[-1].turns] == ["q1", "q2"]


# -- budget ----------------------------------------------------------------------


async def test_budget_refusal_stores_nothing(chat: Chat) -> None:
    chat.service._parts.budget.monthly_usd = Decimal("0.5")
    conversation = await chat.conversation()
    assert await refusal(chat.open(conversation, key=KEY)) == (402, "BUDGET_EXCEEDED")
    assert (chat.store.message_rows, chat.store.keys, chat.idle()) == ({}, {}, True)
    spent: list[bool] = []

    async def authorize() -> None:
        spent.append(True)

    # The same request with a re-authentication goes through; a duplicate spends nothing.
    for _ in range(2):
        events = await chat.ask(conversation, key=KEY, authorize_override=authorize)
        assert status_of(events) == "COMPLETED"
    assert spent == [True]


async def test_a_refused_override_releases_everything(chat: Chat) -> None:
    async def authorize() -> None:
        raise ApiError(403, "REAUTH_REQUIRED")

    work = chat.open(await chat.conversation(), authorize_override=authorize)
    assert await refusal(work) == (403, "REAUTH_REQUIRED")
    assert (chat.store.message_rows, chat.idle()) == ({}, True)


async def test_a_loop_opens_the_circuit_for_openai_profiles_only(chat: Chat) -> None:
    for _ in range(2):
        await chat.ask(await chat.conversation(), "same")
    conversation = await chat.conversation()
    assert await refusal(chat.open(conversation, "same")) == (503, "BUDGET_CIRCUIT_OPEN")
    assert await refusal(chat.open(conversation, "new")) == (503, "BUDGET_CIRCUIT_OPEN")
    events = await chat.ask(conversation, "same", model_profile_id=LOCAL.id)
    assert events[0].name == "message.start"


async def test_a_failing_insert_releases_the_reservation(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(exchange: object) -> None:
        raise ConnectionError

    monkeypatch.setattr(chat.store, "create_exchange", broken)
    with pytest.raises(ConnectionError):
        await chat.open(await chat.conversation())
    assert chat.idle()


# -- conversations -----------------------------------------------------------------


async def test_conversation_crud(chat: Chat) -> None:
    service = chat.service.conversations
    first = await service.create(USER, title="Plans", sensitivity="SENSITIVE", profile_id=None)
    chat.time.advance(1)
    second = await service.create(USER, title=None, sensitivity="PUBLIC", profile_id=FAST.id)
    assert [view.row.id for view in await service.all(USER)] == [second.row.id, first.row.id]
    changed = await service.update(USER, first.row.id, {"title": "New", "pinned": True})
    assert (changed.title, changed.row.pinned) == ("New", True)
    assert (await service.update(USER, first.row.id, {"title": None})).title is None
    assert (await service.update(USER, first.row.id, {})).row.pinned is True
    for bad, expected in (
        ({"active_leaf_id": uuid.uuid4()}, (404, "NOT_FOUND")),
        ({"model_profile_id": uuid.uuid4()}, (422, "MODEL_UNKNOWN")),
    ):
        assert await refusal(service.update(USER, first.row.id, bad)) == expected
    stranger = uuid.uuid4()
    assert await refusal(service.get(stranger, first.row.id)) == (404, "NOT_FOUND")
    assert await service.all(stranger) == []


async def test_active_leaf_can_move_back(chat: Chat) -> None:
    conversation = await chat.conversation()
    await chat.ask(conversation, "q1")
    old = chat.answer().id
    await chat.ask(conversation, "q1 edited", parent=at(None))
    await chat.service.conversations.update(USER, conversation, {"active_leaf_id": old})
    await chat.ask(conversation, "q2")
    assert [turn.content for turn in chat.mock.payloads[-1].turns][::2] == ["q1", "q2"]


async def test_deleting_a_conversation_ends_its_stream(chat: Chat) -> None:
    provider = chat.use(ListProvider(hold=True))
    conversation = await chat.conversation()
    source = await chat.open(conversation)
    await settle()
    await chat.service.delete_conversation(USER, conversation)
    assert (provider.active, status_of(await read_all(source))) == (0, "CANCELLED")
    assert len(chat.service._parts.gateway._findings) == 0
    await until(chat.idle)
    message = chat.answer().id
    assert await refusal(chat.service.resume(USER, message, 0)) == (404, "NOT_FOUND")
    assert await refusal(chat.service.cancel(USER, message)) == (404, "NOT_FOUND")
    assert await refusal(chat.service.delete_conversation(USER, conversation)) == (404, "NOT_FOUND")


async def test_search_and_tree(chat: Chat) -> None:
    service = chat.service.conversations
    view = await service.create(USER, title="Trip", sensitivity="SENSITIVE", profile_id=None)
    await chat.ask(view.row.id, "x" * 100 + " Zanzibar " + "y" * 100)
    [hit] = await service.search(USER, "ZANZI")
    assert (hit.title, "Zanzibar" in hit.snippet, len(hit.snippet)) == ("Trip", True, 128)
    assert [item.message_id for item in await service.search(USER, "trip")] == [None]
    assert await service.search(uuid.uuid4(), "trip") == []
    tree = await service.tree(USER, view.row.id)
    assert [item.row.role for item in tree] == ["user", "assistant"]
    assert tree[1].content == text_of(
        await read_all(await chat.service.resume(USER, tree[1].row.id, 0))
    )


async def test_search_is_limited(chat: Chat) -> None:
    service = chat.service.conversations
    for _ in range(55):
        await service.create(USER, title="same", sensitivity="PUBLIC", profile_id=None)
    assert len(await service.search(USER, "same")) == 50
