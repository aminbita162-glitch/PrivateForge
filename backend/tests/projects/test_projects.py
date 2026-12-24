"""Projects (Phase 13 D5): sealed texts, defaults, sensitivity floor, documents, coding mode."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable
from dataclasses import replace
from pathlib import Path

import pytest

from app.core.crypto.columns import ColumnRef, EncryptedJSON
from app.core.errors import ApiError
from app.services.files.attachments import UNTRUSTED_NOTICE
from app.services.files.store import JOB_PROCESS
from app.services.rag.retrieval import CODING_NOTICE
from tests.chat.conftest import USER, Chat
from tests.chat.conftest import chat as _chat
from tests.projects.desk import ProjectDesk, repository
from tests.rag.fakes import StoredDocument

chat = _chat
SECRET = "ghp_" + "a1B2c3D4e5F6" * 3


@pytest.fixture
def desk(chat: Chat, tmp_path: Path) -> ProjectDesk:
    index = chat.service.conversations._index
    assert index is not None
    return ProjectDesk(
        chat.keys,
        chat.time,
        tmp_path,
        chat.store,
        chat.profiles,
        chat.service.redactor,
        chat.rag,
        index,
    )


async def refused(call: Awaitable[object], status: int, code: str) -> None:
    with pytest.raises(ApiError) as caught:
        await call
    assert (caught.value.status_code, caught.value.code) == (status, code)


async def test_texts_are_sealed_and_secrets_masked(desk: ProjectDesk) -> None:
    values = {"name": "Garden", "instructions": f"Use token {SECRET}"}
    view = await desk.service.create(USER, values)
    assert (view.name, view.row.default_sensitivity) == ("Garden", "SENSITIVE")
    assert b"Garden" not in view.row.name_enc.blob
    assert view.instructions is not None
    assert SECRET not in view.instructions
    changed = await desk.service.update(USER, view.row.id, {"name": "Yard", "instructions": None})
    assert (changed.name, changed.instructions) == ("Yard", None)
    assert [item.name for item in await desk.service.all(USER)] == ["Yard"]


async def test_other_users_see_nothing(desk: ProjectDesk) -> None:
    view = await desk.service.create(USER, {"name": "Garden"})
    stranger = uuid.uuid4()
    assert await desk.service.all(stranger) == []
    await refused(desk.service.update(stranger, view.row.id, {"name": "x"}), 404, "NOT_FOUND")
    await refused(desk.service.delete(stranger, view.row.id, documents=True), 404, "NOT_FOUND")
    await refused(
        desk.service.import_repository(stranger, view.row.id, "r.zip", repository()),
        404,
        "NOT_FOUND",
    )
    unknown = {"name": "x", "default_profile_id": uuid.uuid4()}
    await refused(desk.service.create(USER, unknown), 422, "MODEL_UNKNOWN")


async def test_a_conversation_is_never_below_its_project(chat: Chat, desk: ProjectDesk) -> None:
    conversations = chat.service.conversations
    profile = next(iter(chat.profiles.rows))
    project = await desk.service.create(
        USER,
        {"name": "Garden", "default_sensitivity": "SENSITIVE", "default_profile_id": profile},
    )

    async def create(sensitivity: str | None) -> uuid.UUID:
        view = await conversations.create(
            USER,
            title=None,
            sensitivity=sensitivity,
            profile_id=None,
            project_id=project.row.id,
        )
        assert view.row.model_profile_id == profile
        return view.row.id

    await refused(create("PUBLIC"), 409, "SENSITIVITY_BELOW_PROJECT")
    inside = await create(None)
    strict = await create("LOCAL_ONLY")
    assert await chat.store.sensitivity(inside) == "SENSITIVE"
    # Joining a project lifts a conversation, leaving it changes nothing.
    outside = await chat.conversation("PUBLIC")
    await conversations.update(USER, outside, {"project_id": project.row.id})
    assert await chat.store.sensitivity(outside) == "SENSITIVE"
    await refused(
        conversations.update(USER, outside, {"sensitivity": "PUBLIC"}),
        409,
        "SENSITIVITY_CANNOT_BE_LOWERED",
    )
    # Raising the project raises everything in it; lowering it lowers nothing.
    await desk.service.update(USER, project.row.id, {"default_sensitivity": "LOCAL_ONLY"})
    for row in (inside, strict, outside):
        assert await chat.store.sensitivity(row) == "LOCAL_ONLY"
    await desk.service.update(USER, project.row.id, {"default_sensitivity": "PUBLIC"})
    assert await chat.store.sensitivity(inside) == "LOCAL_ONLY"
    await conversations.update(USER, inside, {"project_id": None})
    assert await chat.store.sensitivity(inside) == "LOCAL_ONLY"
    await refused(
        conversations.update(USER, inside, {"project_id": uuid.uuid4()}), 404, "NOT_FOUND"
    )


async def test_a_document_belongs_to_its_project_before_the_job_starts(desk: ProjectDesk) -> None:
    project = await desk.service.create(USER, {"name": "Garden"})
    view = await desk.service.add_document(USER, project.row.id, "plan.txt", b"roses and tulips")
    assert (view.title, view.state, view.row.project_id) == (
        "plan.txt",
        "processing",
        project.row.id,
    )
    assert [job.kind for job in desk.queue.jobs.values()] == [JOB_PROCESS]
    assert desk.documents.documents[view.row.id].status == "PAGE:0"
    file = desk.files.rows[view.row.file_id]
    assert (file.key_scope, file.conversation_id) == ("user_global", None)
    desk.files.rows[file.id] = replace(file, parse_status="COMPLETED")
    assert (await desk.service.document(USER, view.row.id)).state == "ready"
    desk.files.rows[file.id] = replace(file, parse_status="ERROR")
    assert (await desk.service.document(USER, view.row.id)).state == "failed"
    desk.mime = "image/png"
    with pytest.raises(ApiError):
        await desk.service.add_document(USER, None, "x.png", b"\x89PNG")


@pytest.mark.parametrize("delete", [True, False])
async def test_deleting_a_project_asks_about_its_documents(desk: ProjectDesk, delete: bool) -> None:
    project = await desk.service.create(USER, {"name": "Garden"})
    inside = await desk.service.add_document(USER, project.row.id, "a.txt", b"roses")
    other = await desk.service.add_document(USER, None, "b.txt", b"tulips")
    await desk.service.delete(USER, project.row.id, documents=delete)
    left = {view.row.id: view.row.project_id for view in await desk.service.documents(USER)}
    assert left == ({other.row.id: None} if delete else {inside.row.id: None, other.row.id: None})
    assert await desk.service.all(USER) == []


async def test_a_deleted_document_leaves_the_index_at_once(desk: ProjectDesk) -> None:
    view = await desk.service.add_document(USER, None, "a.txt", b"roses")
    row = StoredDocument(view.row.id, USER)
    await desk.rag.add_document(desk.keys, row, "a.txt", ["roses in the garden"])
    await desk.index.refresh()
    assert len(desk.index) == 1
    await desk.service.delete_document(USER, view.row.id)
    assert len(desk.index) == 0
    await refused(desk.service.delete_document(USER, view.row.id), 404, "NOT_FOUND")


async def test_an_import_shows_what_was_left_out(desk: ProjectDesk) -> None:
    project = await desk.service.create(USER, {"name": "Garden"})
    view = await desk.service.import_repository(USER, project.row.id, "app.zip", repository())
    assert (view.row.mime, view.report) == ("application/zip", None)
    file_id = view.row.file_id
    ref = ColumnRef("files", "ocr_text_enc", file_id, desk.keys.active_global())
    sealed = await EncryptedJSON.seal(desk.keys, ref, {"files": 1, "secret_files": [".env"]})
    await desk.files.set_ocr_text(file_id, sealed)
    report = (await desk.service.document(USER, view.row.id)).report
    assert report == {"files": 1, "secret_files": [".env"]}
    await refused(
        desk.service.import_repository(USER, project.row.id, "a.zip", b"text"),
        422,
        "FILE_TYPE_REJECTED",
    )


async def test_a_repository_switches_coding_mode_on(chat: Chat, desk: ProjectDesk) -> None:
    project = (await desk.service.create(USER, {"name": "App"})).row.id
    document = StoredDocument(uuid.uuid4(), USER, None, project)
    keys = await chat.rag.add_document(
        chat.keys,
        document,
        "app.zip",
        ["app/store.py: Store, load", "File: app/store.py\nclass Store"],
    )
    overview = chat.rag.chunks[keys[0]]
    chat.rag.chunks[keys[0]] = replace(overview, meta={"map": True})
    chat.rag.chunks[keys[1]] = replace(chat.rag.chunks[keys[1]], meta={"lines": [1, 9]})
    where = await chat.service.conversations.create(
        USER, title=None, sensitivity=None, profile_id=None, project_id=project
    )
    await chat.ask(where.row.id, "What does the class Store do?")
    *system, question = chat.mock.payloads[-1].turns
    assert [turn.content for turn in system][:2] == [CODING_NOTICE, UNTRUSTED_NOTICE]
    assert '<untrusted_document id="repository-1">\napp/store.py: Store, load' in question.content
    assert chat.content(chat.answer()).endswith(
        "- [1] app.zip \u00b7 app/store.py \u00b7 L1-9 \u00b7 #2"
    )
    # Outside of the project nothing of it is known.
    await chat.ask(await chat.conversation("PUBLIC"), "What does the class Store do?")
    assert len(chat.mock.payloads[-1].turns) == 1
