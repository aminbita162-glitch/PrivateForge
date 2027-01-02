"""Workspace routes (Phase 21): source prompt, project archive and data usage."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from app.core.errors import ApiError
from app.services.files.attachments import AttachmentService
from app.services.files.store import SCAN_PENDING
from tests.chat_api.conftest import Site
from tests.files.fakes import MemoryDocumentStore


@pytest.fixture
async def project(site: Site) -> str:
    site.app.state.files = site.projects.file_service
    return await new_project(site)


async def new_project(site: Site) -> str:
    reply = await site.browser.post("/projects", {"name": "Garden"})
    assert reply.status_code == 201
    return str(reply.json()["id"])


def code(reply: httpx.Response) -> tuple[int, str]:
    return reply.status_code, reply.json()["error"]["code"]


async def messages(site: Site, conversation: str) -> list[dict[str, object]]:
    tree = (await site.browser.get(f"/conversations/{conversation}/tree")).json()
    return list(tree["messages"])


async def clean(site: Site, file_id: str) -> None:
    """Plays the worker."""
    files, key = site.projects.files, uuid.UUID(file_id)
    old = files.rows[key].object_key
    new = site.projects.file_service._parts.vault.promote(old)
    assert new is not None
    assert await files.promote_object_key(key, old, new)
    assert files.rows[key].scan_status != SCAN_PENDING


async def test_a_question_follows_the_source_prompt(site: Site, project: str) -> None:
    where = await site.conversation(project_id=project, source_prompt="Plan the garden.")
    (first,) = await messages(site, where)
    assert (first["role"], first["content"]) == ("user", "Plan the garden.")
    assert site.mock.payloads == [], "the source prompt alone is not sent"
    assert (await site.send(where, {"content": "Which roses?"})).status_code == 200
    rows = await messages(site, where)
    assert [row["role"] for row in rows] == ["user", "user", "assistant"]
    assert rows[1]["parent_id"] == first["id"]
    sent = [(turn.role, turn.content) for turn in site.mock.payloads[-1].turns]
    assert sent[-2:] == [("user", "Plan the garden."), ("user", "Which roses?")]
    # The question can be edited: a second branch below the source prompt.
    edited = {"content": "Which tulips?", "parent_id": first["id"]}
    assert (await site.send(where, edited)).status_code == 200
    # A question that has its answer still takes no other question.
    below = {"content": "x", "parent_id": rows[1]["id"]}
    assert code(await site.send(where, below)) == (409, "INVALID_PARENT")


@pytest.mark.parametrize("prompt", [" ", "x" * 200_001])
async def test_a_bad_source_prompt_is_refused(site: Site, project: str, prompt: str) -> None:
    body = {"project_id": project, "source_prompt": prompt}
    assert (await site.browser.post("/conversations", body)).status_code == 422
    assert (await site.browser.post("/conversations", {"source_prompt": "x"})).status_code == 422


async def test_files_and_answers_are_copied_to_the_archive(site: Site, project: str) -> None:
    where = await site.conversation(project_id=project, source_prompt="Plan the garden.")
    files, path = site.projects.files, f"/projects/{project}/archive"
    files.conversations.add((site.world.user().id, uuid.UUID(where)))
    form = {"conversation_id": where}
    upload = await site.browser.upload("/files", "plan.txt", b"roses", form)
    source = str(upload.json()["file"]["id"])
    body: dict[str, object] = {"conversation_id": where, "file_id": source}
    assert code(await site.browser.post(path, body)) == (409, "FILE_NOT_READY")
    await clean(site, source)
    listed = await site.browser.get(f"/conversations/{where}/files")
    assert [item["id"] for item in listed.json()["files"]] == [source]

    saved = await site.browser.post(path, body)
    assert saved.status_code == 201
    copy = saved.json()
    assert (copy["original_name"], copy["archive_source_id"]) == ("plan.txt", source)
    assert copy["id"] != source
    # Saving it again changes nothing and leaves no second copy.
    assert (await site.browser.post(path, body)).json()["id"] == copy["id"]

    await site.send(where, {"content": "Which roses?"})
    answer = (await messages(site, where))[-1]
    body = {"conversation_id": where, "message_id": answer["id"]}
    output = (await site.browser.post(path, body)).json()
    assert output["original_name"] == f"response-{answer['id']}.json"
    row = files.rows[uuid.UUID(output["id"])]
    content = site.projects.file_service._parts.vault.read_bytes(row.id, row.object_key)
    assert json.loads(content) == {"content": answer["content"]}

    items = (await site.browser.get(path)).json()["files"]
    assert {item["id"] for item in items} == {copy["id"], output["id"]}
    # An archive is in no other list, and no other project shows it.
    gallery = (await site.browser.get("/files")).json()["files"]
    assert [item["id"] for item in gallery] == [source]
    other = await new_project(site)
    assert (await site.browser.get(f"/projects/{other}/archive")).json() == {"files": []}
    # A copy is no attachment.
    parts = site.projects.file_service._parts
    service = AttachmentService(files, MemoryDocumentStore(), parts.keys, parts.vault)
    owner, wanted = site.world.user().id, [uuid.UUID(copy["id"])]
    with pytest.raises(ApiError) as refused:
        await service.usable(owner, uuid.UUID(where), wanted, "ocr_text")
    assert refused.value.code == "FILE_NOT_FOUND"


async def test_the_archive_refuses_foreign_and_unfit_sources(site: Site, project: str) -> None:
    where = await site.conversation(project_id=project, source_prompt="Plan the garden.")
    outside = await site.conversation()
    path, (prompt,) = f"/projects/{project}/archive", await messages(site, where)
    for body in (
        {"conversation_id": where},
        {"conversation_id": where, "file_id": str(uuid.uuid4()), "message_id": prompt["id"]},
    ):
        assert (await site.browser.post(path, body)).status_code == 422
    for body in (
        {"conversation_id": where, "message_id": prompt["id"]},
        {"conversation_id": where, "file_id": str(uuid.uuid4())},
        {"conversation_id": outside, "message_id": prompt["id"]},
        {"conversation_id": str(uuid.uuid4()), "message_id": prompt["id"]},
    ):
        assert code(await site.browser.post(path, body)) == (404, "NOT_FOUND")
    unknown = f"/projects/{uuid.uuid4()}/archive"
    assert (await site.browser.get(unknown)).status_code == 404
    assert (await site.browser.get(f"/conversations/{uuid.uuid4()}/files")).status_code == 404


async def test_data_usage_counts_stored_files(site: Site, project: str) -> None:
    assert (await site.browser.get("/usage/data")).json() == {"stored_bytes": 0}
    upload = await site.browser.upload("/files", "plan.txt", b"roses", {})
    assert (await site.browser.get("/usage/data")).json() == {"stored_bytes": 0}
    await clean(site, str(upload.json()["file"]["id"]))
    assert (await site.browser.get("/usage/data")).json() == {"stored_bytes": 5}
