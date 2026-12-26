"""Export of one installation and import into another one with other keys (Phase 16 D8)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

import pytest

from app.core.clock import FrozenClock
from app.services.chat.states import Status
from app.services.export.age import AgeError
from app.services.export.archive import ArchiveError, ConversationDoc
from tests.export.desk import IDENTITY, Content, Desk, fill, new_desk


@pytest.fixture
async def old(clock: FrozenClock, tmp_path: Path) -> Desk:
    return await new_desk(clock, tmp_path / "old")


@pytest.fixture
async def new(clock: FrozenClock, tmp_path: Path) -> Desk:
    return await new_desk(clock, tmp_path / "new")


async def saved(desk: Desk, path: Path) -> Path:
    path.write_bytes(await desk.exported())
    return path


def scanned(desk: Desk) -> None:
    """The worker found nothing."""
    for key, row in desk.files.rows.items():
        desk.files.rows[key] = replace(row, scan_status="CLEAN")


def conversation(desk: Desk, path: Path) -> ConversationDoc:
    items = desk.importer._items(path, IDENTITY)
    [found] = [item for item in items if isinstance(item, ConversationDoc)]
    return found


async def test_everything_comes_back(old: Desk, new: Desk, tmp_path: Path) -> None:
    content = await fill(old)
    path = await saved(old, tmp_path / "x.age")
    assert old.audit.actions == ["content.exported"]
    report = await new.importer.run(new.user, path, IDENTITY)
    assert report.added == {
        "projects": 1,
        "memory_items": 1,
        "documents": 1,
        "files": 2,
        "conversations": 1,
        "messages": 4,
    }
    assert (report.kept, report.refused, report.foreign) == ({}, [], [])
    assert new.audit.actions == ["content.imported"]
    # Files start again in quarantine.
    assert {row.scan_status for row in new.files.rows.values()} == {"PENDING"}
    kinds = sorted(job.kind for job in new.queue.jobs.values())
    assert kinds == ["document.embed", "file.process", "file.process"]
    assert new.projects.links == {content.document: content.project}
    assert new.chat.files == {content.messages[0]: [content.attachment]}

    # The second export says the same, apart from the answer that nobody finishes any more.
    scanned(new)
    first, second = conversation(old, path), conversation(new, await saved(new, tmp_path / "y.age"))
    unfinished = first.messages[3]
    assert unfinished.status is Status.STREAMING
    changes = {"status": Status.CANCELLED, "completed_at": unfinished.created_at}
    expected = (*first.messages[:3], unfinished.model_copy(update=changes))
    assert second == first.model_copy(update={"messages": expected})
    assert (first.title, first.messages[2].content) == ("The garden", "Tulips.")


async def test_an_import_can_be_repeated(old: Desk, new: Desk, tmp_path: Path) -> None:
    content = await fill(old)
    path = await saved(old, tmp_path / "x.age")
    await new.importer.run(new.user, path, IDENTITY)
    # An import that stopped in the middle: one answer and one file never arrived.
    del new.chat.message_rows[content.messages[3]]
    del new.files.rows[content.attachment]
    new.chat.files.clear()
    report = await new.importer.run(new.user, path, IDENTITY)
    assert report.added == {"messages": 1, "files": 1}
    assert report.kept["conversations"] == 1
    assert new.chat.files == {content.messages[0]: [content.attachment]}
    assert len(new.chat.message_rows) == 4


async def test_a_new_branch_of_the_other_side_stays(old: Desk, new: Desk, tmp_path: Path) -> None:
    content = await fill(old)
    path = await saved(old, tmp_path / "x.age")
    await new.importer.run(new.user, path, IDENTITY)
    lost = new.chat.message_rows.pop(content.messages[1])
    mine = uuid.uuid4()
    new.chat.message_rows[mine] = replace(lost, id=mine)
    await new.importer.run(new.user, path, IDENTITY)
    rows = new.chat.message_rows
    assert rows[mine].branch_index == 0
    assert rows[content.messages[1]].branch_index == 2


async def test_a_deleted_conversation_comes_back(old: Desk, new: Desk, tmp_path: Path) -> None:
    content = await fill(old)
    path = await saved(old, tmp_path / "x.age")
    await new.importer.run(new.user, path, IDENTITY)
    new.chat.deleted.add(content.conversation)
    report = await new.importer.run(new.user, path, IDENTITY)
    assert (report.added["conversations"], report.added["messages"]) == (1, 4)


async def test_rows_of_another_user_are_not_touched(old: Desk, tmp_path: Path) -> None:
    content = await fill(old)
    path = await saved(old, tmp_path / "x.age")
    before = dict(old.chat.message_rows)
    report = await old.importer.run(uuid.uuid4(), path, IDENTITY)
    assert report.added == {}
    assert {content.project, content.conversation, content.memory} <= set(report.foreign)
    assert old.chat.message_rows == before


async def test_a_damaged_archive_writes_nothing(old: Desk, new: Desk, tmp_path: Path) -> None:
    await fill(old)
    whole = await old.exported()
    path = tmp_path / "x.age"
    path.write_bytes(whole[: len(whole) - 4096])
    with pytest.raises(ArchiveError):
        await new.importer.run(new.user, path, IDENTITY)
    path.write_bytes(whole)
    with pytest.raises(AgeError):
        await new.importer.run(new.user, path, b"another key")
    assert (new.chat.rows, new.files.rows, new.audit.events) == ({}, {}, [])


async def test_a_lost_file_does_not_stop_the_export(old: Desk, new: Desk, tmp_path: Path) -> None:
    content = await fill(old)
    old.vault.remove(old.files.rows[content.attachment].object_key)
    path = await saved(old, tmp_path / "x.age")
    assert new.importer.verify(path, IDENTITY).missing == (content.attachment,)
    report = await new.importer.run(new.user, path, IDENTITY)
    assert report.added["files"] == 1
    assert content.attachment not in new.files.rows


async def test_a_type_that_is_not_allowed_any_more(old: Desk, new: Desk, tmp_path: Path) -> None:
    content: Content = await fill(old)
    path = await saved(old, tmp_path / "x.age")
    new.mime = "application/x-msdownload"
    report = await new.importer.run(new.user, path, IDENTITY)
    assert set(report.refused) == {content.library_file, content.attachment}
    assert new.documents.documents == {}
