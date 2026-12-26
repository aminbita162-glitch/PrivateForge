"""Watchlist, glossary, default sensitivity, quota and usage reports (Phase 15 D4, D6)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.services.audit import Action
from app.services.usage.budget import UsageRow
from app.services.usage.periods import Period, period_start, report_start
from app.services.usersettings import MAX_TERMS, UserSettingsService
from tests.auth.conftest import error_code
from tests.chat_api.conftest import Site
from tests.privacy.samples import secret_samples
from tests.usage.fakes import FAST, LOCAL
from tests.voice.fakes import MemorySettings

EMPTY = {
    "default_sensitivity": "SENSITIVE",
    "watchlist": [],
    "glossary": [],
    "escrow_confirmed": False,
}
CHANGED = {
    "default_sensitivity": "LOCAL_ONLY",
    "watchlist": [
        {"text": "Project Falcon", "is_regex": False},
        {"text": r"ACME-\d+", "is_regex": True},
    ],
    "glossary": ["PrivateForge"],
    "escrow_confirmed": True,
}


def rows(site: Site) -> MemorySettings:
    service = site.privacy.settings
    assert isinstance(service, UserSettingsService)
    assert isinstance(service.rows, MemorySettings)
    return service.rows


async def test_settings_are_kept_encrypted_and_change_with_a_reauthentication(site: Site) -> None:
    browser = site.browser
    assert (await browser.get("/settings")).json() == EMPTY
    refused = await browser.send("PUT", "/settings", CHANGED)
    assert (refused.status_code, error_code(refused)) == (403, "REAUTH_REQUIRED")
    await site.reauth("policy_change")
    assert (await browser.send("PUT", "/settings", CHANGED)).status_code == 204
    assert (await browser.get("/settings")).json() == CHANGED
    # One re-authentication is good for one change.
    assert (await browser.send("PUT", "/settings", EMPTY)).status_code == 403
    [sealed] = rows(site).rows.values()
    assert b"Falcon" not in sealed.blob
    [event] = rows(site).events
    assert (event.action, event.target) == (Action.POLICY_CHANGE, "user_settings")


async def test_they_apply_to_the_next_chat(site: Site) -> None:
    await site.reauth("policy_change")
    public = {**CHANGED, "default_sensitivity": "PUBLIC"}
    assert (await site.browser.send("PUT", "/settings", public)).status_code == 204
    for body in ({}, {"temporary": True}):
        conversation = await site.conversation(**body)
        view = (await site.browser.get(f"/conversations/{conversation}")).json()
        assert view["sensitivity"] == "PUBLIC"
        await site.send(conversation, {"content": "ACME-12 is Project Falcon"})
        assert site.mock.payloads[-1].turns[-1].content == "<CUSTOM_1> is <CUSTOM_2>"
    explicit = await site.conversation(sensitivity="LOCAL_ONLY")
    view = (await site.browser.get(f"/conversations/{explicit}")).json()
    assert view["sensitivity"] == "LOCAL_ONLY"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"watchlist": [{"text": "fine"}, {"text": "(", "is_regex": True}]}, "WATCHLIST_INVALID"),
        ({"watchlist": [{"text": r"(a+)+$", "is_regex": True}]}, "WATCHLIST_INVALID"),
        ({"watchlist": [{"text": secret_samples()["github_token"]}]}, "SETTINGS_HAVE_SECRET"),
        ({"glossary": [secret_samples()["github_token"]]}, "SETTINGS_HAVE_SECRET"),
        ({"watchlist": [{"text": "   "}]}, "VALIDATION_ERROR"),
        ({"glossary": ["x"] * (MAX_TERMS + 1)}, "VALIDATION_ERROR"),
        ({"default_sensitivity": "SECRET"}, "VALIDATION_ERROR"),
        ({"theme": "dark"}, "VALIDATION_ERROR"),
    ],
)
async def test_unusable_settings_are_refused(
    site: Site, change: dict[str, object], code: str
) -> None:
    await site.reauth("policy_change")
    reply = await site.browser.send("PUT", "/settings", {**EMPTY, **change})
    assert (reply.status_code, error_code(reply)) == (422, code)
    assert rows(site).rows == {}


async def test_a_quota_takes_the_place_of_the_limit(site: Site) -> None:
    browser = site.browser
    body = {"monthly_usd": "0.0001"}
    assert (await browser.send("PUT", "/usage/budget/quota", body)).status_code == 403
    await site.reauth()
    assert (await browser.send("PUT", "/usage/budget/quota", body)).status_code == 422
    await site.reauth()
    too_much = await browser.send("PUT", "/usage/budget/quota", {"monthly_usd": "1000.01"})
    assert (too_much.status_code, error_code(too_much)) == (422, "QUOTA_ABOVE_LIMIT")
    await site.reauth()
    reply = await browser.send("PUT", "/usage/budget/quota", {"monthly_usd": "0.01"})
    assert reply.status_code == 204
    usage = (await browser.get("/usage")).json()
    assert [Decimal(usage[name]) for name in ("limit_usd", "quota_usd")] == [
        Decimal(1000),
        Decimal("0.01"),
    ]
    caps = {row["window"]: Decimal(row["cap_usd"]) for row in usage["budget"]}
    assert caps == {
        "hourly": Decimal("0.001"),
        "daily": Decimal("0.002"),
        "monthly": Decimal("0.01"),
    }
    conversation = await site.conversation()
    refused = await site.send(conversation, {"content": "hi"})
    assert (refused.status_code, error_code(refused)) == (402, "BUDGET_EXCEEDED")
    await site.reauth()
    assert (
        await browser.send("PUT", "/usage/budget/quota", {"monthly_usd": None})
    ).status_code == 204
    assert (await site.send(conversation, {"content": "hi"})).status_code == 200
    assert [event.target for event in site.budget_store.events] == ["budget_quota"] * 2


async def test_only_an_administrator_sets_the_quota(site: Site) -> None:
    await site.reauth()
    site.world.set_user(role="user")
    reply = await site.browser.send("PUT", "/usage/budget/quota", {"monthly_usd": None})
    assert (reply.status_code, error_code(reply)) == (403, "FORBIDDEN")


@pytest.mark.parametrize("period", ["day", "week", "month"])
async def test_the_report_groups_by_period_and_profile(site: Site, period: Period) -> None:
    me = uuid.UUID((await site.browser.get("/auth/me")).json()["id"])
    now = site.world.clock.now()
    since = report_start(now, period)

    def used(user: uuid.UUID, ts: datetime, profile: uuid.UUID) -> UsageRow:
        return UsageRow(user, ts, profile, 10, 20, Decimal("0.5"))

    site.budget_store.ledger += [
        used(me, since - timedelta(seconds=1), FAST.id),
        used(me, since, FAST.id),
        used(me, now, FAST.id),
        used(me, now, FAST.id),
        used(me, now, LOCAL.id),
        used(uuid.uuid4(), now, FAST.id),
    ]
    reply = (await site.browser.get(f"/usage?period={period}")).json()
    assert reply["period"] == period
    assert datetime.fromisoformat(reply["since"]) == since
    found = [
        (datetime.fromisoformat(item["start"]), item["model_profile_id"], item["requests"])
        for item in reply["series"]
    ]
    current = period_start(now, period)
    assert found == [
        (since, str(FAST.id), 1),
        (current, str(FAST.id), 2),
        (current, str(LOCAL.id), 1),
    ]
    assert (reply["series"][1]["tokens_in"], reply["series"][1]["tokens_out"]) == (20, 40)
    assert Decimal(reply["series"][1]["cost_usd"]) == 1


async def test_an_unknown_period_is_refused(site: Site) -> None:
    assert (await site.browser.get("/usage?period=year")).status_code == 422


@pytest.mark.parametrize(
    ("period", "start", "since"),
    [
        ("day", (2026, 3, 1), (2026, 1, 31)),
        ("week", (2026, 2, 23), (2025, 12, 8)),
        ("month", (2026, 3, 1), (2025, 4, 1)),
    ],
)
def test_periods(period: Period, start: tuple[int, ...], since: tuple[int, ...]) -> None:
    sunday = datetime(2026, 3, 1, 23, 59, tzinfo=UTC)
    year, month, day = start
    assert period_start(sunday, period) == datetime(year, month, day, tzinfo=UTC)
    year, month, day = since
    assert report_start(sunday, period) == datetime(year, month, day, tzinfo=UTC)
