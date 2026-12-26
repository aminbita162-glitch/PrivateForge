"""Phase 10 end to end on the service level: ingress, preview, send, restore, replay."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Sequence
from dataclasses import replace

import pytest

from app.core.errors import ApiError
from app.services.audit import Action
from app.services.privacy.attestation import EgressStatus
from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.redaction import PrivacyError
from app.services.privacy.ruleset import default_ruleset
from app.services.providers.base import ErrorCode, StreamError, Turn
from app.services.providers.mock import MockScript
from tests.chat.conftest import USER, Chat, ListProvider, deltas, read_all, status_of, text_of
from tests.privacy.fakes import inline_redactor
from tests.privacy.test_redaction import TOKEN, BrokenAnalyzer
from tests.timing import until

MAIL = "sara@example.org"


def everything_stored(chat: Chat) -> str:
    """Opened content of every message, title and chunk, plus the raw rows and the logs."""
    vault, store = chat.service.vault, chat.store
    parts = [vault.content(row) for row in store.message_rows.values()]
    parts += [vault.title(row) or "" for row in store.rows.values()]
    for (owner, seq), value in store.chunk_rows.items():
        parts.append(json.dumps(vault.report(owner, seq, value)))
        parts += [text for _, text in vault.deltas(owner, seq, value)]
    parts += [repr(store.keys), repr(chat.privacy.egress.records), chat.logs.getvalue()]
    return "\n".join(parts)


async def test_a_secret_never_gets_past_the_ingress(chat: Chat) -> None:
    conversation = await chat.conversation()
    await chat.service.conversations.update(USER, conversation, {"title": f"about {TOKEN}"})
    events = await chat.ask(conversation, f"my key is {TOKEN}, mail {MAIL}")
    report = events[1]
    assert (report.seq, report.name) == (2, "privacy.report")
    assert report.data["secrets_masked"] == 1
    assert report.data["counts"]["EMAIL"] == 1
    stored = everything_stored(chat)
    assert TOKEN not in stored
    assert MAIL in stored
    sent = str(chat.mock.payloads)
    assert TOKEN not in sent
    assert "[SECRET:" in sent
    preview = await chat.service.preview(USER, chat.answer().id)
    assert preview.payload is not None
    assert TOKEN not in str(preview.payload)
    book = await chat.service._parts.gateway._parts.pseudonyms.book(conversation)
    assert list(book._originals.values()) == [MAIL]


async def test_the_answer_is_restored_for_the_user_and_in_storage(chat: Chat) -> None:
    provider = chat.use(ListProvider(deltas("Dear <EM", "AIL_1", ">, hi <ORG_7> a<b")))
    conversation = await chat.conversation()
    events = await chat.ask(conversation, f"write to {MAIL}")
    expected = f"Dear {MAIL}, hi <ORG_7> a<b"
    assert text_of(events) == expected
    assert chat.content(chat.answer()) == expected
    replay = await read_all(await chat.service.resume(USER, chat.answer().id, 0))
    assert replay == events
    # The restored answer goes back out with the same placeholder.
    await chat.ask(conversation, "again")
    assert [turn.content for turn in provider.payloads[-1].turns] == [
        "write to <EMAIL_1>",
        "Dear <EMAIL_1>, hi <ORG_7> a<b",
        "again",
    ]
    assert MAIL not in str(provider.payloads)
    assert MAIL not in chat.logs.getvalue()


async def test_preview_audit_and_payload_are_the_same_bytes(chat: Chat) -> None:
    conversation = await chat.conversation()
    for text in (f"mail {MAIL}", "and omid@example.org"):
        await chat.ask(conversation, text)
        preview = await chat.service.preview(USER, chat.answer().id)
        assert preview.payload is not None
        sent = chat.mock.payloads[-1]
        assert preview.payload.canonical() == sent.canonical()
        record = chat.privacy.egress.records[-1]
        assert record.payload_sha256 == sent.sha256()
        assert record.status is EgressStatus.ALLOWED
    assert len(chat.privacy.egress.records) == chat.mock.calls == 2


async def test_local_only_has_no_preview_no_audit_and_no_send(chat: Chat) -> None:
    conversation = await chat.conversation("LOCAL_ONLY")
    assert status_of(await chat.ask(conversation, f"mail {MAIL}")) == "FAILED"
    preview = await chat.service.preview(USER, chat.answer().id)
    assert preview.payload is None
    assert (chat.mock.calls, chat.privacy.egress.records) == (0, [])
    assert chat.privacy.pseudonyms.rows == {}


async def test_raised_before_the_send_is_blocked_and_audited(chat: Chat) -> None:
    conversation = await chat.conversation()
    source = await chat.open(conversation, "hello")
    # The stream task has not run yet: another request raises the sensitivity first.
    row = chat.store.rows[conversation]
    chat.store.rows[conversation] = replace(row, sensitivity="LOCAL_ONLY")
    events = await read_all(source)
    assert events[-2].data == {"code": "PRIVACY_BLOCKED", "retriable": False}
    assert (status_of(events), chat.mock.calls) == ("FAILED", 0)
    assert [event.action for event in chat.privacy.audit.events] == [Action.POLICY_VIOLATION]
    assert chat.privacy.egress.records[-1].status is EgressStatus.DENIED
    assert chat.idle()


async def test_without_an_audit_row_nothing_is_sent(chat: Chat) -> None:
    chat.privacy.egress.error = OSError("database gone")
    events = await chat.ask(await chat.conversation())
    assert events[-2].data["code"] == "PRIVACY_BLOCKED"
    assert chat.mock.calls == 0
    assert chat.idle()


async def test_ch10_a_broken_redactor_sends_and_stores_nothing(chat: Chat) -> None:
    conversation = await chat.conversation()
    gateway = chat.service._parts.gateway
    working = gateway.redactor
    gateway.redactor = inline_redactor(BrokenAnalyzer())
    for _ in range(3):
        with pytest.raises(PrivacyError) as caught:
            await chat.open(conversation, f"key {TOKEN}")
        assert caught.value.status_code == 503
    assert (chat.mock.calls, chat.store.message_rows, chat.store.keys) == (0, {}, {})
    assert chat.idle()
    gateway.redactor = working
    assert status_of(await chat.ask(conversation)) == "COMPLETED"


class DiesLater:
    """Answers the ingress check and fails on the payload."""

    def __init__(self) -> None:
        self.engine = PrivacyEngine(default_ruleset())
        self.left = 1

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        self.left -= 1
        if self.left < 0:
            raise RuntimeError(text)
        return self.engine.analyze(text, profile, watchlist)


async def test_ch10_a_crash_after_the_ingress_check(chat: Chat) -> None:
    chat.service._parts.gateway.redactor = inline_redactor(DiesLater())
    with pytest.raises(PrivacyError):
        await chat.open(await chat.conversation())
    assert (chat.mock.calls, chat.privacy.egress.records, chat.store.message_rows) == (0, [], {})
    assert chat.idle()


async def test_cancel_keeps_held_text(chat: Chat) -> None:
    chat.use(ListProvider(deltas("a <PERS"), hold=True))
    source = await chat.open(await chat.conversation())
    reader = asyncio.create_task(read_all(source))
    message = chat.answer().id
    live = chat.service._live[message]
    await until(lambda: any(event.name == "token" for event in live.events))
    await chat.service.cancel(USER, message)
    assert text_of(await reader) == "a <PERS"
    assert chat.content(chat.answer()) == "a <PERS"


async def test_preview_of_an_unknown_message(chat: Chat) -> None:
    with pytest.raises(ApiError) as caught:
        await chat.service.preview(USER, uuid.uuid4())
    assert caught.value.code == "NOT_FOUND"


async def test_every_attempt_has_its_own_audit_row(chat: Chat) -> None:
    """Squid sees one CONNECT per attempt; usage and budget count the request once."""
    chat.mock.script = MockScript.ERROR_FIRST
    task = asyncio.create_task(chat.ask(await chat.conversation()))
    await until(lambda: chat.mock.calls == 1)
    await chat.time.pass_time(5)
    assert status_of(await task) == "FAILED"
    records = chat.privacy.egress.records
    assert len(records) == chat.mock.calls == 3
    assert {record.payload_sha256 for record in records} == {chat.mock.payloads[0].sha256()}
    assert chat.budget_store.ledger == []


async def test_the_gated_provider_sends_only_its_own_payload(chat: Chat) -> None:
    source = await chat.open(await chat.conversation())
    provider = next(iter(chat.service._live.values())).job.provider
    await read_all(source)
    calls = chat.mock.calls
    forged = replace(chat.mock.payloads[0], turns=(Turn("user", MAIL),))
    assert [event async for event in provider.stream(forged)] == [
        StreamError(ErrorCode.PRIVACY_BLOCKED)
    ]
    assert chat.mock.calls == calls


# -- answers are checked before the next question ----------------------------------


class RecordingAnalyzer:
    """The real engine; every text it reads, and whether it works."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.broken = False
        self._engine = PrivacyEngine(default_ruleset())

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        self.texts.append(text)
        if self.broken:
            raise RuntimeError
        return self._engine.analyze(text, profile, watchlist)


def recorded(chat: Chat) -> RecordingAnalyzer:
    analyzer = RecordingAnalyzer()
    chat.service._parts.gateway.redactor = inline_redactor(analyzer)
    return analyzer


async def test_the_next_question_finds_its_history_checked(chat: Chat) -> None:
    analyzer = recorded(chat)
    chat.use(ListProvider(deltas("Ask ", "omid@example.org")))
    conversation = await chat.conversation()
    await chat.ask(conversation, "first")
    await until(lambda: not chat.service._ahead and chat.idle())
    # A question is read when it comes in and when it goes out, the answer once, after its end.
    assert analyzer.texts == ["first", "first", "Ask omid@example.org"]
    analyzer.texts.clear()
    await chat.ask(conversation, "second")
    await until(lambda: not chat.service._ahead and chat.idle())
    assert analyzer.texts == ["second", "second"]
    assert [turn.content for turn in chat.mock.payloads[-1].turns] == [
        "first",
        "Ask <EMAIL_1>",
        "second",
    ]


async def test_an_answer_that_could_not_be_checked_ahead_stops_the_next_question(
    chat: Chat,
) -> None:
    analyzer = recorded(chat)
    provider = chat.use(ListProvider(deltas("Ask ", "omid@example.org"), pauses=[1]))
    conversation = await chat.conversation()
    source = await chat.open(conversation, "first")
    analyzer.broken = True
    reading = asyncio.create_task(read_all(source))
    await chat.time.pass_time(1)
    assert status_of(await reading) == "COMPLETED"
    await until(lambda: not chat.service._ahead and chat.idle())
    with pytest.raises(PrivacyError):
        await chat.ask(conversation, "second")
    assert provider.calls == 1
    analyzer.broken = False
    reading = asyncio.create_task(chat.ask(conversation, "second"))
    await until(lambda: provider.calls == 2)
    await chat.time.pass_time(1)
    await reading
    assert provider.payloads[-1].turns[1].content == "Ask <EMAIL_1>"


async def test_the_end_of_a_conversation_ends_the_check(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(origin: object, text: str) -> None:
        started.set()
        await release.wait()

    monkeypatch.setattr(chat.service._parts.gateway, "learn", slow)
    conversation = await chat.conversation()
    await chat.ask(conversation)
    await started.wait()
    (task,) = chat.service._ahead.values()
    await chat.service.delete_conversation(USER, conversation)
    await until(task.done)
    assert task.cancelled()
    assert not chat.service._ahead
