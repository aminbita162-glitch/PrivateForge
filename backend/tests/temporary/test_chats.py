"""Temporary chats (Phase 13 D7): same rules as every chat, and nothing left at the end."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace

import pytest

from app.core.crypto.aead import CryptoError
from app.core.errors import ApiError
from app.services.chat.service import SendRequest
from app.services.files.attachments import UNTRUSTED_NOTICE, ImageMode
from app.services.privacy.approvals import ApprovalState
from app.services.temporary.files import MAX_BYTES
from app.services.temporary.service import IDLE_S, MAX_CHATS, TemporaryChat
from app.services.temporary.worker import Processed
from tests.chat.conftest import USER, ListProvider, deltas
from tests.temporary.conftest import Desk
from tests.timing import until

SECRET = "ghp_" + "a1B2c3D4e5F6" * 3


async def ask(
    world: TemporaryChat,
    content: str,
    attachments: tuple[uuid.UUID, ...] = (),
    image_mode: ImageMode = "ocr_text",
) -> str:
    request = SendRequest(
        key=f"key-{uuid.uuid4()}",
        content=content,
        attachments=attachments,
        image_mode=image_mode,
    )
    source = await world.chat.send(USER, world.conversation_id, request)
    async for _ in source.frames():
        pass
    row = await world.store.conversation(USER, world.conversation_id)
    assert row is not None
    assert row.active_leaf_id is not None
    return world.store.message_rows[row.active_leaf_id].status


async def test_it_answers_like_any_chat_and_stores_nothing(desk: Desk) -> None:
    before = (dict(desk.chat.store.rows), dict(desk.chat.store.message_rows))
    world = await desk.open()
    assert await ask(world, f"mail to sara@example.org, token {SECRET}") == "COMPLETED"
    sent = desk.chat.mock.payloads[-1].turns[-1].content
    # The same gateway: class S is gone, class P has its placeholder.
    assert SECRET not in sent
    assert "sara@example.org" not in sent
    assert "<EMAIL_1>" in sent
    assert (desk.chat.store.rows, desk.chat.store.message_rows) == before
    assert (desk.chat.store.keys, desk.chat.store.chunk_rows) == ({}, {})
    assert desk.chat.privacy.pseudonyms.rows == {}
    # The egress row is there for the reconciliation; it does not name the chat.
    [record] = desk.chat.privacy.egress.records
    assert record.conversation_id is None
    assert record.payload_sha256 == desk.chat.mock.payloads[-1].sha256()


async def test_a_local_only_chat_never_goes_out(desk: Desk) -> None:
    world = await desk.open("LOCAL_ONLY")
    await ask(world, "hello")
    assert desk.chat.mock.payloads == []
    assert desk.chat.privacy.egress.records == []


async def test_nobody_else_finds_it(desk: Desk) -> None:
    world = await desk.open()
    await ask(world, "hello")
    message = next(iter(world.store.message_rows))
    assert desk.chats.find(USER, [message]) is world
    assert desk.chats.find(uuid.uuid4(), [message, world.conversation_id]) is None
    assert desk.chats.find(USER, [uuid.uuid4()]) is None
    assert await desk.chat.service.conversations.all(USER) == []


async def test_a_file_is_sealed_on_the_tmpfs_and_used(desk: Desk) -> None:
    world = await desk.open()
    file_id = await desk.upload(world, b"roses in the garden")
    await desk.settled(world)
    assert desk.worker.seen == [("plan.txt", "text/plain", b"roses in the garden")]
    [stored] = desk.left()
    assert b"roses" not in stored.read_bytes()
    assert (await world.files.status(USER, file_id)).parse_status == "COMPLETED"
    url = await world.files.download_url(USER, file_id)
    assert str(file_id) in url
    assert await ask(world, "what is in it?", attachments=(file_id,)) == "COMPLETED"
    *system, question = desk.chat.mock.payloads[-1].turns
    assert [turn.content for turn in system] == [UNTRUSTED_NOTICE]
    assert "roses" in question.content
    # A file of a question stays with it; a free one can be deleted with its bytes.
    with pytest.raises(ApiError):
        await world.files.delete(USER, file_id)
    other = await desk.upload(world)
    await desk.settled(world)
    await world.files.delete(USER, other)
    assert desk.left() == [stored]


async def test_a_picture_needs_the_same_approval(desk: Desk) -> None:
    world = await desk.open()
    file_id = await desk.upload(world)
    row = world.file_store.rows[file_id]
    world.file_store.rows[file_id] = replace(row, mime="image/png")
    desk.worker.result = Processed(
        "CLEAN", "COMPLETED", ocr_text="a login", hidden={"EMAIL": 1}, image=b"clean pixels"
    )
    await desk.settled(world)
    desk.chat.use(ListProvider(deltas("ok")))
    asking = asyncio.create_task(ask(world, "look", (file_id,), "sanitized"))
    # The picture is read in a thread, so the limit is time and not a number of loop turns.
    await until(lambda: bool(world.approvals.rows))
    [approval] = world.approvals.rows.values()
    assert desk.chats.find(USER, [approval.id]) is world
    assert world.chat.decisions is not None
    view = await world.chat.decisions.decide(USER, approval.id, approve=True)
    assert (view.approval.state, view.hidden) == (ApprovalState.APPROVED, {"EMAIL": 1})
    assert await asking == "COMPLETED"
    assert desk.chat.privacy.approvals.rows == {}


@pytest.mark.parametrize(
    "result",
    [ConnectionRefusedError(), TimeoutError(), Processed("INFECTED", "ERROR"), Processed()],
)
async def test_a_file_without_a_good_answer_stays_blocked(
    desk: Desk, result: Processed | Exception
) -> None:
    world = await desk.open()
    desk.worker.result = result
    file_id = await desk.upload(world)
    await desk.settled(world)
    status = (await world.files.status(USER, file_id)).scan_status
    assert status == (
        "INFECTED" if isinstance(result, Processed) and result.scan_status != "ERROR" else "ERROR"
    )
    assert desk.left() == []
    with pytest.raises(ApiError) as caught:
        await ask(world, "what is in it?", attachments=(file_id,))
    assert caught.value.code == "FILE_BLOCKED"


async def test_all_files_together_have_ten_megabytes(desk: Desk) -> None:
    world = await desk.open()
    await desk.upload(world, b"a" * (MAX_BYTES - 10))
    with pytest.raises(ApiError) as caught:
        await desk.upload(world, b"b" * 11)
    assert (caught.value.status_code, caught.value.code) == (413, "TEMPORARY_FILES_FULL")
    # A sanitized copy that has no space is left out: the picture cannot be sent then.
    desk.worker.result = Processed("CLEAN", "COMPLETED", ocr_text="x", image=b"c" * 11)
    await desk.settled(world)
    assert len(world.file_store.rows) == 1


async def test_after_thirty_minutes_nothing_is_left(desk: Desk) -> None:
    world, other = await desk.open(), await desk.open()
    await desk.upload(world)
    await desk.settled(world)
    await ask(world, "hello")
    row = next(iter(world.store.message_rows.values()))
    desk.chat.time.advance(IDLE_S - 1)
    desk.chats.find(USER, [other.conversation_id])
    await desk.chats.sweep()
    assert len(desk.chats) == 2
    desk.chat.time.advance(1)
    await desk.chats.sweep()
    assert len(desk.chats) == 1
    assert desk.chats.find(USER, [world.conversation_id, row.id]) is None
    assert desk.left() == []
    assert not world.directory.exists()
    # Whoever still has the sealed text cannot read it.
    with pytest.raises(CryptoError):
        world.chat.vault.content(row)


async def test_a_running_answer_keeps_the_chat(desk: Desk) -> None:
    world = await desk.open()
    desk.chat.use(ListProvider(deltas("slow"), hold=True))
    asking = asyncio.create_task(ask(world, "hello"))
    await until(lambda: world.chat.busy)
    desk.chat.time.advance(IDLE_S * 2)
    await desk.chats.sweep()
    assert len(desk.chats) == 1
    assert desk.chat.service.active_streams == 1
    await world.chat.shutdown()
    assert await asking == "PARTIAL"
    assert desk.chat.service.active_streams == 0


async def test_ending_a_chat_stops_its_file_and_its_answer(desk: Desk) -> None:
    world = await desk.open()
    desk.worker.go.clear()
    await desk.upload(world)
    desk.chat.use(ListProvider(deltas("slow"), hold=True))
    asking = asyncio.create_task(ask(world, "hello"))
    await until(lambda: world.chat.busy)
    await desk.chats.drop(world.conversation_id)
    await asyncio.gather(asking, return_exceptions=True)
    assert (desk.left(), desk.chat.service.active_streams, len(desk.chats)) == ([], 0, 0)
    await desk.chats.drop(world.conversation_id)


async def test_the_number_of_chats_is_limited(desk: Desk) -> None:
    for _ in range(MAX_CHATS):
        await desk.open()
    with pytest.raises(ApiError) as caught:
        await desk.open()
    assert caught.value.code == "TOO_MANY_TEMPORARY_CHATS"


async def test_the_start_removes_what_a_crash_left(desk: Desk) -> None:
    old = desk.directory / "old" / "q" / "x"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"sealed")

    async def once(_seconds: float) -> None:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await desk.chats.run(once)
    assert not desk.directory.exists()
