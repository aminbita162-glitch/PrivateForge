"""Project, import and document routes (C5, Phase 13 D5, D6)."""

from __future__ import annotations

import uuid

import pytest

from tests.chat_api.conftest import Site
from tests.projects.desk import repository


async def project(site: Site, **body: object) -> dict[str, object]:
    reply = await site.browser.post("/projects", {"name": "Garden", **body})
    assert reply.status_code == 201
    return dict(reply.json())


async def test_projects(site: Site) -> None:
    made = await project(site, instructions="Be brief", default_sensitivity="LOCAL_ONLY")
    path = f"/projects/{made['id']}"
    changed = await site.browser.send("PATCH", path, {"name": "Yard"})
    assert changed.json() == {**made, "name": "Yard"}
    assert (await site.browser.get("/projects")).json() == {"projects": [changed.json()]}
    where = await site.browser.post("/conversations", {"project_id": made["id"]})
    assert (where.json()["sensitivity"], where.json()["project_id"]) == ("LOCAL_ONLY", made["id"])
    below = {"project_id": made["id"], "sensitivity": "PUBLIC"}
    reply = await site.browser.post("/conversations", below)
    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "SENSITIVITY_BELOW_PROJECT")
    # What happens to the documents has to be said.
    assert (await site.browser.send("DELETE", path)).status_code == 422
    assert (await site.browser.send("DELETE", f"{path}?documents=keep")).status_code == 204
    kept = await site.browser.get(f"/conversations/{where.json()['id']}")
    assert (kept.json()["sensitivity"], kept.json()["project_id"]) == ("LOCAL_ONLY", None)


@pytest.mark.parametrize("body", [{}, {"name": " "}, {"name": "x", "color": "red"}])
async def test_a_bad_project_is_refused(site: Site, body: dict[str, object]) -> None:
    assert (await site.browser.post("/projects", body)).status_code == 422


async def test_documents(site: Site) -> None:
    made = await project(site)
    form = {"project_id": str(made["id"])}
    reply = await site.browser.upload("/documents", "plan.txt", b"roses and tulips", form)
    assert reply.status_code == 201
    item = reply.json()
    assert (item["title"], item["state"], item["project_id"], item["report"]) == (
        "plan.txt",
        "processing",
        made["id"],
        None,
    )
    assert (await site.browser.get("/documents")).json() == {"documents": [item]}
    path = f"/documents/{item['id']}"
    assert (await site.browser.get(path)).json() == item
    assert (await site.browser.send("DELETE", path)).status_code == 204
    assert (await site.browser.get(path)).status_code == 404


async def test_import(site: Site) -> None:
    made = await project(site)
    path = f"/projects/{made['id']}/import"
    good = await site.browser.upload(path, "app.zip", repository())
    assert (good.status_code, good.json()["mime"]) == (201, "application/zip")
    bad = await site.browser.upload(path, "app.zip", b"no archive")
    assert (bad.status_code, bad.json()["error"]["code"]) == (422, "FILE_TYPE_REJECTED")
    other = f"/projects/{uuid.uuid4()}/import"
    missing = await site.browser.upload(other, "app.zip", repository())
    assert missing.status_code == 404
