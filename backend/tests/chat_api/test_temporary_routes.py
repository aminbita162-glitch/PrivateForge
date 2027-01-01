"""Temporary chats over the ordinary routes (Phase 13 D7)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.services.temporary.service import TemporaryChats, TemporaryParts
from tests.chat_api.conftest import Site
from tests.temporary.conftest import StubWorker


@pytest.fixture
def chats(site: Site, tmp_path: Path) -> TemporaryChats:
    found = TemporaryChats(
        TemporaryParts(
            chat=site.chat._parts,
            directory=tmp_path / "temporary",
            worker=StubWorker(),
            detector=lambda _: "text/plain",
        )
    )
    site.app.state.temporary = found
    site.app.state.files = site.projects.file_service
    return found


async def test_the_whole_life_of_a_temporary_chat(site: Site, chats: TemporaryChats) -> None:
    browser = site.browser
    made = await browser.post("/conversations", {"temporary": True, "sensitivity": "PUBLIC"})
    assert made.status_code == 201
    path = f"/conversations/{made.json()['id']}"
    form = {"conversation_id": made.json()["id"]}
    file = (await browser.upload("/files", "plan.txt", b"roses", form)).json()["file"]
    [world] = chats._chats.values()
    for task in list(world.files._tasks):
        await task
    status = (await browser.get(f"/files/{file['id']}")).json()
    assert status["file"]["parse_status"] == "COMPLETED"
    download = await browser.http.get(status["url"])
    assert download.content == b"roses"
    reply = await browser.send(
        "POST",
        f"{path}/messages",
        {"content": "hello", "attachments": [file["id"]]},
        headers={"Idempotency-Key": f"key-{uuid.uuid4()}"},
    )
    assert reply.status_code == 200
    assert '"status":"COMPLETED"' in reply.text
    tree = (await browser.get(f"{path}/tree")).json()
    assert [item["role"] for item in tree["messages"]] == ["user", "assistant"]
    assert [item["attachments"] for item in tree["messages"]] == [1, 0]
    message = f"/messages/{tree['active_leaf_id']}"
    assert (await browser.get(f"{message}/egress-preview")).status_code == 200
    # It is in no list and in no search, and the database twin has no row.
    assert (await browser.get("/conversations")).json() == {"conversations": []}
    assert (await browser.get("/search?q=hello")).json() == {"hits": []}
    assert (await browser.get("/files")).json() == {"files": []}
    assert site.store.rows == {}
    assert (await browser.send("DELETE", path)).status_code == 204
    assert len(chats) == 0
    for gone in (path, f"{path}/tree", f"/files/{file['id']}", f"{message}/egress-preview"):
        assert (await browser.get(gone)).status_code == 404
    assert (await browser.send("DELETE", path)).status_code == 404


async def test_it_has_no_project(site: Site, chats: TemporaryChats) -> None:
    body = {"temporary": True, "project_id": str(uuid.uuid4())}
    assert (await site.browser.post("/conversations", body)).status_code == 422
    assert len(chats) == 0
