"""Dual control over HTTP: re-authentication, roles, and what an execution does."""

from __future__ import annotations

import uuid

import pytest

from app.services.operations.model import PHRASES, Kind, State
from tests.auth.conftest import EMAIL, error_code
from tests.chat_api.conftest import Site
from tests.operations.conftest import Office

RECIPIENT = "age1" + "q" * 58


async def test_request_list_and_cancel(office: Office) -> None:
    browser = office.site.browser
    empty = (await browser.get("/admin/operations")).json()
    assert (empty["offline_key"], empty["items"]) == (office.key.public.label, [])
    assert {item["kind"]: item["phrase"] for item in empty["kinds"]} == dict(PHRASES)
    body = {"kind": "global_purge", "confirmation": PHRASES[Kind.GLOBAL_PURGE]}
    refused = await browser.post("/admin/operations", body)
    assert (refused.status_code, error_code(refused)) == (403, "REAUTH_REQUIRED")
    made = await office.request()
    assert made.status_code == 201
    [item] = (await browser.get("/admin/operations")).json()["items"]
    assert item == made.json()
    assert (item["state"], item["break_glass"]) == ("PENDING", False)
    row = office.store.rows[uuid.UUID(item["id"])]
    assert f"{item['line']}\n".encode() == row.message
    # One re-authentication, one request.
    assert (await browser.post("/admin/operations", body)).status_code == 403
    path = f"/admin/operations/{item['id']}/cancel"
    assert (await browser.send("POST", path, headers={"X-CSRF-Token": None})).status_code == 403
    assert (await browser.post(path)).status_code == 204
    assert error_code(await browser.post(path)) == "OPERATION_STATE"


async def test_a_global_purge_removes_everything_after_the_whole_way(office: Office) -> None:
    site = office.site
    conversation = await site.conversation(title="Falcon")
    await site.send(conversation, {"content": "hello"})
    early = (await office.request()).json()["id"]
    assert error_code(await office.execute(early)) == "COOLDOWN_ACTIVE"
    await site.browser.post(f"/admin/operations/{early}/cancel")

    operation = await office.cooled(Kind.GLOBAL_PURGE)
    wrong = await office.execute(operation, signature="garbage")
    assert (wrong.status_code, error_code(wrong)) == (403, "SIGNATURE_INVALID")
    assert (await site.browser.get(f"/conversations/{conversation}")).status_code == 200
    done = await office.execute(operation)
    assert (done.status_code, done.json()) == (200, {"state": "EXECUTED"})
    assert (await site.browser.get("/conversations")).json()["conversations"] == []
    assert (await site.browser.get("/search?q=hello")).json()["hits"] == []
    assert office.content.purged == [office.world.user().id]
    assert {job.kind for job in office.jobs.jobs.values()} == {"object.purge"}
    assert error_code(await office.execute(operation)) == "OPERATION_STATE"


async def test_totp_disable_ends_every_session(office: Office) -> None:
    operation = await office.cooled(Kind.TOTP_DISABLE)
    assert (await office.execute(operation)).json() == {"state": "EXECUTED"}
    assert (await office.site.browser.get("/auth/me")).status_code == 401
    user = office.world.user(EMAIL)
    assert (user.totp_enabled, user.totp_secret_enc) == (False, None)
    assert "totp.disabled" in office.world.store.actions()


async def test_work_of_the_host_stays_authorized(office: Office) -> None:
    operation = await office.cooled(Kind.KEK_ROTATION)
    assert (await office.execute(operation)).json() == {"state": "AUTHORIZED"}
    assert office.store.rows[uuid.UUID(operation)].state == State.AUTHORIZED


async def test_an_export_is_bound_to_its_recipient(office: Office) -> None:
    params: dict[str, object] = {"recipient": RECIPIENT}
    assert error_code(await office.request(Kind.FULL_EXPORT)) == "PARAMS_INVALID"
    operation = await office.cooled(Kind.FULL_EXPORT, params)
    other: dict[str, object] = {"recipient": "age1" + "p" * 58}
    assert error_code(await office.execute(operation, other)) == "PARAMS_MISMATCH"
    assert (await office.execute(operation, params)).json() == {"state": "AUTHORIZED"}


@pytest.mark.parametrize("role", ["admin", "user"])
async def test_only_the_owner(office: Office, role: str) -> None:
    office.world.set_user(role=role)
    assert (await office.site.browser.get("/admin/operations")).status_code == 403
    assert (await office.request()).status_code == 403


async def test_without_a_database_there_is_no_dual_control(site: Site) -> None:
    reply = await site.browser.get("/admin/operations")
    assert (reply.status_code, error_code(reply)) == (503, "SERVICE_UNAVAILABLE")


async def test_unknown_operations(office: Office) -> None:
    await office.site.reauth("dual_control")
    path = f"/admin/operations/{uuid.uuid4()}/execute"
    reply = await office.site.browser.post(path, {"signature": "x"})
    assert (reply.status_code, error_code(reply)) == (404, "NOT_FOUND")


async def test_the_settings_page_cannot_see_or_change_the_key(office: Office) -> None:
    browser = office.site.browser
    settings = (await browser.get("/settings")).json()
    assert "offline_key" not in settings
    await office.site.reauth("policy_change")
    forged = {**settings, "offline_key": "x"}
    assert (await browser.send("PUT", "/settings", forged)).status_code == 422
    await office.site.reauth("policy_change")
    assert (await browser.send("PUT", "/settings", settings)).status_code == 204
    assert await office.control.public_key(office.world.user().id) == office.key.public
