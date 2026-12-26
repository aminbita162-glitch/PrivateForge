"""Local-first titles and summaries (Phase 11 D4) and an absent local model (CH-5)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace

import httpx2
import pytest

from app.services.chat.jobs import SUMMARY, TITLE
from app.services.chat.service import SUMMARY_LABEL, ChatService
from app.services.providers.base import Turn
from app.services.providers.local import LocalProvider
from tests.chat.conftest import USER, Chat, status_of, text_of
from tests.timing import until
from tests.usage.fakes import FAST, LOCAL

ANSWER = "Local words"
LONG = "word " * 300


@dataclass
class LocalServer:
    """The chat route of the local model server; `up = False` refuses connections."""

    up: bool = True
    systems: list[str] = field(default_factory=list)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        first = json.loads(request.content)["messages"][0]
        self.systems.append(first["content"] if first["role"] == "system" else "")
        if not self.up:
            msg = "synthetic"
            raise httpx2.ConnectError(msg, request=request)
        line = {"message": {"role": "assistant", "content": ANSWER}, "done": True}
        return httpx2.Response(200, text=json.dumps(line) + "\n")


@pytest.fixture
def server(chat: Chat) -> LocalServer:
    server = LocalServer()
    transport = httpx2.MockTransport(server.handle)
    client = httpx2.AsyncClient(base_url="http://ollama:11434", transport=transport)
    chat.registry._local = LocalProvider(http_client=client)
    return server


@pytest.fixture
async def jobs(chat: Chat, server: LocalServer) -> AsyncIterator[Chat]:
    """The chat service with background jobs."""
    chat.service = ChatService(replace(chat.service._parts, background_jobs=True))
    yield chat
    await chat.service.shutdown()


async def test_local_only_gets_answer_and_title_from_the_local_model(
    jobs: Chat, server: LocalServer
) -> None:
    conversation = await jobs.conversation("LOCAL_ONLY")
    events = await jobs.ask(conversation)
    assert (status_of(events), text_of(events)) == ("COMPLETED", ANSWER)
    assert jobs.answer().model_profile_id == LOCAL.id
    await until(lambda: jobs.store.rows[conversation].title_enc is not None)
    assert jobs.service.vault.title(jobs.store.rows[conversation]) == ANSWER
    assert server.systems == ["", TITLE.instruction]
    assert (jobs.mock.calls, jobs.privacy.egress.records) == (0, [])
    # Nothing of it will leave, so nothing is prepared for that.
    assert not jobs.service._ahead
    assert len(jobs.service._parts.gateway._findings) == 0


async def test_a_title_that_exists_is_kept(jobs: Chat, server: LocalServer) -> None:
    conversation = await jobs.conversation("LOCAL_ONLY")
    await jobs.service.conversations.update(USER, conversation, {"title": "mine"})
    await jobs.ask(conversation)
    await until(lambda: not jobs.service._titles and jobs.idle())
    assert jobs.service.vault.title(jobs.store.rows[conversation]) == "mine"
    assert server.systems == [""]


async def test_fast_writes_titles_only_without_a_local_profile(
    jobs: Chat, server: LocalServer
) -> None:
    jobs.profiles.change(LOCAL, is_enabled=False)
    conversation = await jobs.conversation()
    await jobs.ask(conversation)
    await until(lambda: jobs.store.rows[conversation].title_enc is not None)
    assert jobs.mock.calls == len(jobs.privacy.egress.records) == 2
    assert server.systems == []


async def test_local_only_jobs_are_skipped_without_a_local_profile(jobs: Chat) -> None:
    jobs.profiles.change(LOCAL, is_enabled=False)
    row = jobs.store.rows[await jobs.conversation("LOCAL_ONLY")]
    runner = jobs.service._jobs
    assert runner is not None
    assert await runner.profile("LOCAL_ONLY") is None
    assert await runner.title(row, [Turn("user", "hello")]) is None
    assert await runner.summary(row, [Turn("user", "hello")]) is None
    assert jobs.mock.calls == 0


async def test_an_absent_local_model_is_an_error_without_fallback(
    jobs: Chat, server: LocalServer
) -> None:
    server.up = False
    events = await jobs.ask(await jobs.conversation("LOCAL_ONLY"))
    assert (status_of(events), events[-2].data["code"]) == ("FAILED", "PROVIDER_UNAVAILABLE")
    conversation = await jobs.conversation()
    assert status_of(await jobs.ask(conversation)) == "COMPLETED"
    await until(lambda: TITLE.instruction in server.systems and not jobs.service._titles)
    assert jobs.store.rows[conversation].title_enc is None
    # Only the answer of the SENSITIVE conversation went out; its title did not fall back.
    assert jobs.mock.calls == len(jobs.privacy.egress.records) == 1


async def test_turns_that_do_not_fit_are_summarized_once(jobs: Chat, server: LocalServer) -> None:
    jobs.profiles.change(FAST, context_window=2000, params={"max_output_tokens": 100})
    conversation = await jobs.conversation()
    for number in range(4):
        await jobs.ask(conversation, f"{number} {LONG}")
    sent = jobs.mock.payloads[-1]
    assert sent.turns[0] == Turn("system", SUMMARY_LABEL + ANSWER)
    assert [turn.content[0] for turn in sent.turns[1:]] == ["2", "T", "3"]
    preview = await jobs.service.preview(USER, jobs.answer().id)
    assert preview.payload == sent
    assert server.systems.count(SUMMARY.instruction) == 1
