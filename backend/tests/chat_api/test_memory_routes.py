"""Memory routes (C5, Phase 13 D4)."""

from __future__ import annotations

from tests.chat_api.conftest import Site


async def test_create_list_switch_and_delete(site: Site) -> None:
    made = await site.browser.post("/memory", {"content": "  I drink tea  "})
    assert made.status_code == 201
    item = made.json()
    assert (item["content"], item["enabled"], item["source"]) == ("I drink tea", True, "manual")
    path = f"/memory/{item['id']}"
    assert (await site.browser.send("PATCH", path, {"enabled": False})).status_code == 204
    [stored] = (await site.browser.get("/memory")).json()["items"]
    assert stored == {**item, "enabled": False}
    assert (await site.browser.send("DELETE", path)).status_code == 204
    assert (await site.browser.get("/memory")).json() == {"items": []}
    assert (await site.browser.send("DELETE", path)).status_code == 404


async def test_a_secret_or_an_empty_note_is_refused(site: Site) -> None:
    secret = "ghp_" + "a1B2c3D4e5F6" * 3
    reply = await site.browser.post("/memory", {"content": f"token {secret}"})
    assert (reply.status_code, reply.json()["error"]["code"]) == (422, "MEMORY_HAS_SECRET")
    assert secret not in reply.text
    for content in ("", "   ", "x" * 2001):
        assert (await site.browser.post("/memory", {"content": content})).status_code == 422
