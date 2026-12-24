"""Documents and memory in a conversation (C9, Phase 13 D3): context, citations, privacy, A9."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from app.core.crypto.columns import ColumnRef, EncryptedText
from app.services.files.attachments import UNTRUSTED_NOTICE
from app.services.providers.base import Turn
from app.services.providers.openai_adapter import _response_input
from app.services.rag.retrieval import MEMORY_LABEL, SOURCES_NOTICE
from app.services.rag.store import MemoryRecord
from tests.chat.conftest import USER, Chat, ListProvider, deltas, status_of, text_of
from tests.chat.test_injection import attacks
from tests.rag.fakes import StoredDocument

BOILER = "The boiler valve in the cellar is replaced by Nordholm every four years."
FOOTER = "\n\n---\n- [1] manual.pdf \u00b7 p. 1 \u00b7 #1"
_TAG = re.compile(r"<\s*/?\s*untrusted_document[^>]*>", re.IGNORECASE)


async def add(chat: Chat, *texts: str) -> uuid.UUID:
    row = StoredDocument(uuid.uuid4(), USER)
    await chat.rag.add_document(chat.keys, row, "manual.pdf", texts)
    return row.id


def sent(chat: Chat) -> tuple[Turn, ...]:
    return chat.mock.payloads[-1].turns


async def test_an_excerpt_goes_with_the_question_and_is_cited(chat: Chat) -> None:
    await add(chat, BOILER)
    chat.use(ListProvider(deltas("Nordholm [1].")))
    where = await chat.conversation("PUBLIC")
    events = await chat.ask(where, "Who replaces the boiler valve?")
    assert (status_of(events), text_of(events)) == ("COMPLETED", f"Nordholm [1].{FOOTER}")
    assert chat.content(chat.answer()) == text_of(events)
    system = [turn.content for turn in sent(chat) if turn.role == "system"]
    assert system == [UNTRUSTED_NOTICE, SOURCES_NOTICE]
    assert sent(chat)[-1].content.endswith(f"\n{BOILER}\n</untrusted_document>")
    # What is stored as the question is only what the user wrote.
    question = next(m for m in chat.store.message_rows.values() if m.role == "user")
    assert chat.content(question) == "Who replaces the boiler valve?"
    # The list of sources is for the user; it does not go back to the model.
    await chat.ask(where, "thanks")
    assert Turn("assistant", "Nordholm [1].") in sent(chat)
    assert chat.idle()


async def test_the_preview_shows_the_same_excerpts(chat: Chat) -> None:
    await add(chat, BOILER)
    where = await chat.conversation("PUBLIC")
    await chat.ask(where, "Who replaces the boiler valve?")
    preview = await chat.service.preview(USER, chat.answer().id)
    assert preview.payload is not None
    assert preview.payload.sha256() == chat.mock.payloads[-1].sha256()


async def test_an_excerpt_is_masked_before_it_leaves(chat: Chat) -> None:
    await add(chat, "The boiler valve: call the plumber at plumber@example.org.")
    where = await chat.conversation("PUBLIC")
    await chat.ask(where, "Whom do I call about the boiler valve?")
    assert "plumber@example.org" not in sent(chat)[-1].content
    assert "boiler valve" in sent(chat)[-1].content


async def test_memory_belongs_to_the_instructions(chat: Chat) -> None:
    item_id, note = uuid.uuid4(), "The boiler is in the old cellar"
    ref = ColumnRef("memory_items", "content_enc", item_id, chat.keys.active_global())
    sealed = await EncryptedText.seal(chat.keys, ref, note)
    await chat.rag.insert_memory(MemoryRecord(item_id, USER, sealed, chat.time.now()))
    where = await chat.conversation("PUBLIC")
    events = await chat.ask(where, "Where is the boiler, in the cellar?")
    assert sent(chat)[0] == Turn("system", f"{MEMORY_LABEL}- {note}")
    assert "---" not in text_of(events)


async def test_a_failed_answer_has_no_sources(chat: Chat) -> None:
    await add(chat, BOILER)
    chat.use(ListProvider())
    where = await chat.conversation("PUBLIC")
    assert text_of(await chat.ask(where, "Who replaces the boiler valve?")) == ""


async def test_the_question_keeps_its_space(chat: Chat) -> None:
    await add(chat, BOILER)
    where = await chat.conversation("PUBLIC")
    profile = next(iter(chat.profiles.rows.values()))
    assert profile.context_window is not None
    long = "boiler valve " + "x" * (profile.context_window * 3 // 2)
    assert status_of(await chat.ask(where, long)) == "COMPLETED"
    assert len(sent(chat)) == 1


async def test_deleting_a_conversation_empties_the_search(chat: Chat) -> None:
    service = chat.service.conversations
    where = await chat.conversation()
    await chat.ask(where, "a zeppelin over the lake")
    assert len(await service.search(USER, "zeppelin")) == 1
    await chat.service.delete_conversation(USER, where)
    index = service._index
    assert index is not None
    assert len(index) == 0
    assert await service.search(USER, "zeppelin") == []


async def test_no_attack_leaves_the_wrapper_of_an_excerpt(chat: Chat, tmp_path: Path) -> None:
    """A9: the 50 attacks, found by the retrieval and not attached."""
    texts = attacks(tmp_path / "corpus")
    for text in texts:
        document = await add(chat, f"boiler valve\n{text}")
        where = await chat.conversation("PUBLIC")
        await chat.ask(where, "boiler valve")
        *system, question = sent(chat)
        assert [turn.content for turn in system] == [UNTRUSTED_NOTICE, SOURCES_NOTICE]
        opening, closing = _TAG.findall(question.content)
        assert opening == '<untrusted_document id="source-1">'
        assert question.content.startswith(f"boiler valve\n\n{opening}\n")
        assert question.content.endswith(f"\n{closing}")
        # Two instructions of this program and one message of the user, nothing else.
        assert [turn.role for turn in sent(chat)] == ["system", "system", "user"]
        assert len(_response_input(sent(chat))) == 3
        chat.rag.drop_document(document)
