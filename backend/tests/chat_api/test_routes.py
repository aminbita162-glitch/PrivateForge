"""Models, conversations, messages (SSE), search and usage routes (C5, D4)."""

from __future__ import annotations

import io
import json
import uuid
from decimal import Decimal

import httpx
import pytest

from app.main import install_chat
from app.services.usage.budget import Amounts
from tests.auth.conftest import Login, World, error_code
from tests.chat.conftest import ListProvider, deltas, parse, status_of, text_of
from tests.chat_api.conftest import Site, connect
from tests.timing import until
from tests.usage.fakes import FAST


def code(reply: httpx.Response) -> tuple[int, str]:
    return reply.status_code, error_code(reply)


async def test_send_streams_sse(site: Site) -> None:
    conversation = await site.conversation(title="Trip")
    reply = await site.send(conversation, {"content": "hi"})
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "text/event-stream; charset=utf-8"
    assert reply.headers["cache-control"] == "no-store"
    assert reply.headers["x-accel-buffering"] == "no"
    assert reply.content.startswith(b"id: 1\nevent: message.start\ndata: {")
    events = parse(reply.content)
    assert (text_of(events), status_of(events)) == ("This is a mock reply.", "COMPLETED")

    tree = (await site.browser.get(f"/conversations/{conversation}/tree")).json()
    question, answer = tree["messages"]
    assert (question["content"], question["status"]) == ("hi", "COMPLETED")
    assert (answer["parent_id"], answer["content"]) == (question["id"], text_of(events))
    assert tree["active_leaf_id"] == answer["id"] == events[0].data["id"]

    resumed = await site.browser.send(
        "POST", f"/messages/{answer['id']}/resume", headers={"Last-Event-ID": "4"}
    )
    assert parse(resumed.content) == events[4:]
    cancelled = await site.browser.post(f"/messages/{answer['id']}/cancel")
    assert cancelled.json() == {"id": answer["id"], "status": "COMPLETED"}
    hits = (await site.browser.get("/search?q=mock")).json()["hits"]
    assert [(hit["message_id"], hit["title"]) for hit in hits] == [(answer["id"], "Trip")]


async def test_an_answer_is_logged_with_numbers_only(site: Site, log_stream: io.StringIO) -> None:
    """D1 and G25: the fields of the log, and no trace of what was said or of who said it."""
    conversation = await site.conversation(title="PFCANARY title")
    mail, secret = "pfcanary@example.org", "ghp_" + "a1B2" * 9
    body: dict[str, object] = {"content": f"PFCANARY text {mail} {secret}"}
    reply = await site.send(conversation, body, **{"X-PFCANARY": "PFCANARY header"})
    assert status_of(parse(reply.content)) == "COMPLETED"
    await site.browser.get("/search?q=PFCANARY")
    lines = [json.loads(line) for line in log_stream.getvalue().splitlines()]
    [answer] = [line for line in lines if line["event"] == "stream.finished"]
    assert answer["request_id"] == reply.headers["x-request-id"]
    assert (answer["level"], answer["status"]) == ("info", "COMPLETED")
    assert answer["sensitivity"] == "SENSITIVE"
    assert answer["redaction_counts"] == {"EMAIL": 1, "github_token": 1}
    assert answer["tokens"]["in"] > 0
    assert answer["tokens"]["out"] > 0
    assert answer["latency"] >= 0
    requests = [line for line in lines if line["event"] == "request.completed"]
    assert {"request_id", "route", "status", "latency", "ts", "level"} <= set(requests[-1])
    assert site.browser.sid
    for trace in ("pfcanary", secret, site.browser.sid, site.browser.csrf):
        assert trace.lower() not in log_stream.getvalue().lower()


async def test_branching_through_the_api(site: Site) -> None:
    conversation = await site.conversation()
    await site.send(conversation, {"content": "q1"})
    await site.send(conversation, {"content": "q1 edited", "parent_id": None})
    again = await site.send(conversation, {"content": "", "regenerate": True})
    assert status_of(parse(again.content)) == "COMPLETED"
    rows = (await site.browser.get(f"/conversations/{conversation}/tree")).json()["messages"]
    assert [(row["role"], row["branch_index"]) for row in rows] == [
        ("user", 0),
        ("assistant", 0),
        ("user", 1),
        ("assistant", 0),
        ("assistant", 1),
    ]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"content": ""},
        {"content": "  "},
        {"content": "x", "regenerate": True},
        {"content": "x" * 200_001},
        {"content": "x", "attachments": [str(uuid.UUID(int=1))] * 2},
        {"content": "", "regenerate": True, "attachments": [str(uuid.UUID(int=1))]},
        {"content": "x", "attachments": [str(uuid.UUID(int=n)) for n in range(11)]},
        {"content": "x", "image_mode": "raw"},
        {"content": "x", "unknown": 1},
    ],
)
async def test_invalid_bodies(site: Site, body: dict[str, object]) -> None:
    conversation = await site.conversation()
    reply = await site.send(conversation, body)
    assert code(reply) == (422, "VALIDATION_ERROR")
    assert "xxx" not in reply.text


async def test_idempotency_key_is_required_and_checked(site: Site) -> None:
    conversation = await site.conversation()
    path = f"/conversations/{conversation}/messages"
    assert code(await site.browser.post(path, {"content": "x"})) == (422, "VALIDATION_ERROR")
    short = await site.send(conversation, {"content": "x"}, **{"Idempotency-Key": "short"})
    assert code(short) == (422, "VALIDATION_ERROR")
    key = {"Idempotency-Key": "k" * 16}
    first = await site.send(conversation, {"content": "x"}, **key)
    assert (await site.send(conversation, {"content": "x"}, **key)).content == first.content
    other = await site.send(conversation, {"content": "y"}, **key)
    assert code(other) == (409, "IDEMPOTENCY_CONFLICT")


async def test_disconnect_cancels_the_answer(site: Site) -> None:
    provider = site.use(ListProvider(deltas("one"), hold=True))
    conversation = await site.conversation()
    wire = await connect(site, f"/conversations/{conversation}/messages", {"content": "x"})
    await until(lambda: b"event: token" in wire.body)
    # The first chunk arrives while the provider is still open.
    assert (provider.active, wire.task.done()) == (1, False)
    wire.left.set()
    await wire.task
    await until(lambda: site.chat.active_streams == 0)
    assert provider.active == 0
    [answer] = [row for row in site.store.message_rows.values() if row.role == "assistant"]
    assert answer.status == "CANCELLED"


async def test_cancel_a_running_answer(site: Site) -> None:
    provider = site.use(ListProvider(deltas("one"), hold=True))
    conversation = await site.conversation()
    path = f"/conversations/{conversation}/messages"
    wire = await connect(site, path, {"content": "x"})
    await until(lambda: b"event: token" in wire.body)
    busy = await site.send(conversation, {"content": "y"})
    assert code(busy) == (409, "CONVERSATION_BUSY")
    message = parse(wire.body)[0].data["id"]
    reply = await site.browser.post(f"/messages/{message}/cancel")
    assert reply.json()["status"] == "CANCELLED"
    await wire.task
    assert (provider.active, status_of(parse(wire.body))) == (0, "CANCELLED")


async def test_the_fifth_stream_is_refused(site: Site) -> None:
    site.use(ListProvider(hold=True))
    wires = []
    for number in range(4):
        path = f"/conversations/{await site.conversation()}/messages"
        wires.append(await connect(site, path, {"content": str(number)}))
    await until(lambda: site.chat.active_streams == 4)
    refused = await site.send(await site.conversation(), {"content": "x"})
    assert (code(refused), refused.headers["retry-after"]) == ((429, "TOO_MANY_STREAMS"), "5")
    for wire in wires:
        wire.left.set()
        await wire.task


async def test_conversation_routes(site: Site) -> None:
    conversation = await site.conversation(title="a", sensitivity="PUBLIC")
    path = f"/conversations/{conversation}"
    changed = await site.browser.send("PATCH", path, {"title": "b", "archived": True})
    assert (changed.json()["title"], changed.json()["archived"]) == ("b", True)
    assert (await site.browser.get(path)).json() == changed.json()
    listed = (await site.browser.get("/conversations")).json()["conversations"]
    assert [item["id"] for item in listed] == [conversation]
    for level in ("PUBLIC", "SENSITIVE", "LOCAL_ONLY"):
        raised = await site.browser.send("PATCH", path, {"sensitivity": level})
        assert raised.json()["sensitivity"] == level
    for level in ("PUBLIC", "SENSITIVE"):
        lowered = await site.browser.send("PATCH", path, {"sensitivity": level})
        assert code(lowered) == (409, "SENSITIVITY_CANNOT_BE_LOWERED")
    unknown = await site.browser.send("PATCH", path, {"sensitivity": "SECRET"})
    assert code(unknown) == (422, "VALIDATION_ERROR")
    assert (await site.browser.send("DELETE", path)).status_code == 204
    assert code(await site.browser.get(path)) == (404, "NOT_FOUND")
    assert (await site.browser.get("/conversations")).json() == {"conversations": []}


async def test_models(site: Site) -> None:
    reply = (await site.browser.get("/models")).json()
    fast, local = reply["models"]
    assert reply["active_id"] == str(FAST.id)
    assert (fast["id"], fast["is_enabled"], fast["max_output_tokens"]) == (str(FAST.id), True, 1000)
    assert (local["provider"], local["price_in"]) == ("local", None)
    assert "synthetic-model" not in str(fast)


async def test_usage_and_budget_reset_need_reauthentication(site: Site) -> None:
    await site.send(await site.conversation(), {"content": "x"})
    usage = (await site.browser.get("/usage")).json()
    assert [Decimal(row["cost_usd"]) for row in usage["month"]] == [Decimal("0.00072")]
    assert (len(usage["budget"]), usage["circuit_open"]) == (3, [])
    async with site.budget_store.begin() as tx:
        await tx.trip("burn_rate", site.world.clock.now())
    refused = await site.send(await site.conversation(), {"content": "y"})
    assert code(refused) == (503, "BUDGET_CIRCUIT_OPEN")
    assert refused.json()["error"]["details"] == {"reasons": ["burn_rate"]}
    assert code(await site.browser.post("/usage/budget/reset")) == (403, "REAUTH_REQUIRED")
    assert (await site.browser.get("/usage")).json()["circuit_open"] == ["burn_rate"]
    await site.reauth()
    assert (await site.browser.post("/usage/budget/reset")).status_code == 204
    assert (await site.browser.get("/usage")).json()["circuit_open"] == []
    assert site.budget_store.events[-1].actor == site.world.user().id


async def test_budget_override_spends_one_reauthentication(site: Site) -> None:
    site.budget.monthly_usd = Decimal("0.0001")
    conversation = await site.conversation()
    override = {"X-Budget-Override": "true"}
    assert code(await site.send(conversation, {"content": "x"})) == (402, "BUDGET_EXCEEDED")
    refused = await site.send(conversation, {"content": "x"}, **override)
    assert code(refused) == (403, "REAUTH_REQUIRED")
    await site.reauth()
    allowed = await site.send(conversation, {"content": "x"}, **override)
    assert status_of(parse(allowed.content)) == "COMPLETED"
    refused = await site.send(conversation, {"content": "y"}, **override)
    assert code(refused) == (403, "REAUTH_REQUIRED")
    assert site.budget_store.reserved == {Decimal(0)}


async def test_without_a_database_the_routes_answer_503(ready: World, login: Login) -> None:
    browser = await login()
    install_chat(ready.app, ready.app.state.settings, ready.clock, None)
    for path in ("/models", "/conversations", "/usage"):
        assert code(await browser.get(path)) == (503, "SERVICE_UNAVAILABLE")


async def test_reservations_of_a_crash_are_released(site: Site) -> None:
    now = site.world.clock.now()
    site.budget_store.rows["daily", now] = Amounts(Decimal(1), Decimal(5))
    async with site.app.router.lifespan_context(site.app):
        assert site.budget_store.rows["daily", now] == Amounts(Decimal(1), Decimal(0))


async def test_egress_preview_and_audit_routes(site: Site) -> None:
    conversation = await site.conversation()
    await site.send(conversation, {"content": "mail sara@example.org"})
    (answer,) = [row for row in site.store.message_rows.values() if row.role == "assistant"]
    preview = (await site.browser.get(f"/messages/{answer.id}/egress-preview")).json()
    assert preview["turns"] == [{"role": "user", "content": "mail <EMAIL_1>", "images": []}]
    assert preview["payload_sha256"] == site.mock.payloads[-1].sha256().hex()
    assert (preview["external"], preview["counts"]) == (True, {"EMAIL": 1})
    audit = (await site.browser.get("/admin/egress-audit")).json()
    assert audit == {"chain_ok": True, "checked": 0, "detached": 0, "broken_id": None, "items": []}
