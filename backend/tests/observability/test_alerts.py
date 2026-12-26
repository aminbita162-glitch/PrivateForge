"""One simulation for every alert (G26), the facts behind them and what the application shows."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
from sqlalchemy.exc import OperationalError

from app.cli.alerts import AlertContext, run_alert_command
from app.cli.main import build_parser
from app.core.clock import FrozenClock
from app.services.observability.alerts import (
    RULES,
    STALE_AFTER,
    Alert,
    Code,
    Events,
    Facts,
    HostFacts,
    KeyState,
    Outcome,
    Result,
    State,
    evaluate,
    is_stale,
    worst,
)
from app.services.observability.chainwatch import ChainWatch
from app.services.observability.facts import assemble, fetch_metrics, load_state, parse_metrics
from app.services.usage.budget import (
    TRIP_BURN_RATE,
    TRIP_HONEYTOKEN,
    TRIP_LOOP,
    BudgetStatus,
    WindowStatus,
)
from tests.chat_api.conftest import Site
from tests.observability.test_metrics import scrape

NOW = datetime(2026, 3, 15, 12, tzinfo=UTC)
CHAINS = {"audit_log": True, "egress_audit": True}


def state(keys: KeyState | None = "unlocked", *alerts: Alert) -> State:
    return State(checked_at=NOW - timedelta(minutes=10), keys=keys, alerts=list(alerts))


QUIET_HOST = HostFacts(
    egress_denied=0,
    reconciled=True,
    backup=Outcome(ok=True, at=NOW - timedelta(hours=20)),
    restore_drill=Outcome(ok=True, at=NOW - timedelta(days=20)),
    previous=state(),
)
QUIET = Facts(
    now=NOW,
    host=QUIET_HOST,
    events=Events(),
    budget={"daily": 0.79, "hourly": 0.0, "monthly": 0.1},
    trips=[],
    disk_used=0.85,
    key_uses=0.79,
    keys="unlocked",
    chains=dict(CHAINS),
)


def host(**changes: object) -> dict[str, object]:
    return {"host": QUIET_HOST.model_copy(update=changes)}


def events(**changes: int) -> dict[str, object]:
    return {"events": Events(**changes)}


#: Alert => (what happens, a part of its text).
SIMULATIONS: Mapping[Code, list[tuple[dict[str, object], str]]] = {
    Code.EGRESS_DENIED: [(host(egress_denied=10), "10 denied")],
    Code.LOGIN_FAILURES: [
        (events(login_failures=5), "5 failures"),
        (events(lockouts=1), "1 lockouts"),
    ],
    Code.POLICY_MISMATCH: [(events(policy_violations=1), "1 refused")],
    Code.PROVIDER_AUTH: [(events(provider_auth_errors=1), "1 answers")],
    Code.BUDGET_80: [({"budget": {"daily": 0.8, "hourly": 0.2}}, "daily 80%")],
    Code.BUDGET_100: [({"budget": {"hourly": 1.0}}, "hourly 100%")],
    Code.DISK_FULL: [({"disk_used": 0.86}, "86% used")],
    Code.BACKUP_FAILED: [
        (host(backup=Outcome(ok=False, at=NOW)), "failed"),
        (host(backup=Outcome(ok=True, at=NOW - timedelta(hours=27))), "27 h ago"),
    ],
    Code.RESTORE_DRILL_FAILED: [
        (host(restore_drill=Outcome(ok=False, at=NOW)), "failed"),
        (host(restore_drill=Outcome(ok=True, at=NOW - timedelta(days=36))), "864 h ago"),
    ],
    Code.AUDIT_CHAIN_MISMATCH: [
        ({"chains": {**CHAINS, name: False}}, name) for name in sorted(CHAINS)
    ],
    Code.RECONCILIATION_MISMATCH: [(host(reconciled=False), "differ")],
    Code.HONEYTOKEN_FAILED: [({"trips": [TRIP_HONEYTOKEN]}, "decoy")],
    Code.CIRCUIT_OPEN: [({"trips": [TRIP_LOOP, TRIP_BURN_RATE]}, "burn_rate, loop")],
    Code.KEY_USES_HIGH: [({"key_uses": 0.8}, "80% of the limit")],
    Code.KEYS_CHANGED: [
        ({"keys": "locked", "key_uses": None}, "unlocked -> locked"),
        (host(previous=state("locked")), "locked -> unlocked"),
        (events(unlocks=2), "unlocked 2 times"),
    ],
    Code.OPERATION_WAITING: [(events(operations_open=1), "1 waiting")],
    Code.BREAK_GLASS: [(events(break_glass=1), "1 used")],
    Code.SOURCE_UNAVAILABLE: [
        (host(egress_denied=None, reconciled=None), "egress log, reconciliation"),
        ({"keys": None, "disk_used": None}, "backend, disk"),
        ({"chains": {**CHAINS, "egress_audit": None}}, "egress_audit"),
        ({"key_uses": None}, "key uses"),
    ],
}
CASES = [
    pytest.param(code, changes, text, id=f"{code.value}-{index}")
    for code, cases in SIMULATIONS.items()
    for index, (changes, text) in enumerate(cases)
]


def test_every_alert_has_a_rule_and_a_simulation() -> None:
    assert set(SIMULATIONS) == set(RULES) == set(Code)


def test_nothing_is_reported_just_below_the_limits() -> None:
    busy = QUIET.model_copy(
        update={**host(egress_denied=9), "events": Events(login_failures=4)},
    )
    assert evaluate(busy).state.alerts == []


@pytest.mark.parametrize(("code", "changes", "text"), CASES)
def test_simulation(code: Code, changes: dict[str, object], text: str) -> None:
    result = evaluate(QUIET.model_copy(update=changes))
    found = {alert.code: alert for alert in result.state.alerts}
    assert text in found[code].detail
    assert set(found) <= {code, Code.CIRCUIT_OPEN}
    assert found[code] in result.raised
    assert found[code].since == NOW


def test_a_job_that_never_ran_and_a_first_check_are_no_alerts() -> None:
    new = HostFacts(egress_denied=0, reconciled=True)
    assert evaluate(QUIET.model_copy(update={"host": new})).state.alerts == []


def test_while_locked_the_chains_and_counters_are_not_expected() -> None:
    locked = QUIET.model_copy(
        update={
            "keys": "locked",
            "key_uses": None,
            "chains": dict.fromkeys(CHAINS),
            **host(previous=state("locked")),
        }
    )
    assert evaluate(locked).state.alerts == []


def test_an_alert_is_raised_once_and_cleared_once() -> None:
    first = evaluate(QUIET.model_copy(update={"disk_used": 0.9}))
    later = {"now": NOW + timedelta(minutes=10), "host": host(previous=first.state)["host"]}
    second = evaluate(QUIET.model_copy(update={**later, "disk_used": 0.91}))
    assert (second.raised, second.cleared) == ([], [])
    [alert] = second.state.alerts
    assert (alert.since, alert.detail) == (NOW, "91% used")
    third = evaluate(QUIET.model_copy(update=later))
    assert (third.state.alerts, third.cleared) == ([], [Code.DISK_FULL])


def test_staleness_and_the_worst_severity() -> None:
    assert is_stale(None, NOW)
    assert not is_stale(state(), NOW)
    assert is_stale(state(), NOW + STALE_AFTER)
    warning = Alert(code=Code.BUDGET_80, severity="warning", detail="x")
    critical = Alert(code=Code.DISK_FULL, severity="critical", detail="x")
    assert [worst(items) for items in ([], [warning], [warning, critical])] == [
        None,
        "warning",
        "critical",
    ]


METRICS = """# HELP pf_keys_unlocked 1 while the keys are loaded.
pf_keys_unlocked 1
pf_key_used_ratio{kind="DEK_GLOBAL"} 0.25
pf_key_used_ratio{kind="K_AUDIT"} 1e-05
pf_disk_used_ratio 0.5
pf_audit_chain_intact{chain="audit_log"} 1
pf_audit_chain_intact{chain="egress_audit"} 0
"""
BUDGET = BudgetStatus([WindowStatus("daily", NOW, Decimal(2), Decimal(1), Decimal(0))], [])


def test_facts_come_from_the_numbers_of_the_backend() -> None:
    facts = assemble(NOW, QUIET_HOST, Events(), BUDGET, METRICS)
    assert (facts.keys, facts.key_uses, facts.disk_used) == ("unlocked", 0.25, 0.5)
    assert facts.chains == {"audit_log": True, "egress_audit": False}
    assert facts.budget == {"daily": 0.5}
    nothing = assemble(NOW, QUIET_HOST, Events(), BUDGET, None)
    assert (nothing.keys, nothing.key_uses, nothing.disk_used) == (None, None, None)
    assert nothing.chains == dict.fromkeys(CHAINS)
    assert parse_metrics("pf_keys_unlocked 0")["pf_keys_unlocked"] == 0


async def test_the_real_metrics_hold_every_number_the_rules_need(
    site: Site, tmp_path: Path
) -> None:
    state = site.app.state
    state.settings = state.settings.model_copy(update={"files_dir": tmp_path})
    state.chainwatch = ChainWatch({}, lambda: True)
    state.chainwatch.intact = {"audit_log": True, "egress_audit": False}
    facts = assemble(NOW, QUIET_HOST, Events(), BUDGET, (await scrape(site)).text)
    assert facts.keys == "unlocked"
    assert facts.key_uses is not None
    assert facts.disk_used is not None
    assert facts.chains == {"audit_log": True, "egress_audit": False}


@pytest.mark.parametrize("status", [200, 500])
def test_the_backend_is_asked_over_http(status: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(status if self.path == "/metrics" else 404)
            self.end_headers()
            self.wfile.write(METRICS.encode())

        def log_message(self, format: str, *args: object) -> None:
            """Quiet."""

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.handle_request, daemon=True).start()
    address = ("127.0.0.1", server.server_port)
    assert fetch_metrics(address) == (METRICS if status == 200 else None)
    server.server_close()
    assert fetch_metrics(address) is None


class Source:
    def __init__(self, error: Exception | None = None) -> None:
        self.asked: list[datetime | None] = []
        self._error = error

    async def events(self, now: datetime, last_check: datetime | None) -> Events:
        self.asked.append(last_check)
        if self._error is not None:
            raise self._error
        return Events(lockouts=1)


async def command(source: Source, text: str) -> tuple[int, list[str]]:
    lines: list[str] = []

    async def budget() -> BudgetStatus:
        return BUDGET

    context = AlertContext(
        FrozenClock(NOW), source, budget, lambda: METRICS, lambda: text, lines.append
    )
    assert build_parser().parse_args(["alerts", "check"]).command == "alerts"
    return await run_alert_command(context), lines


async def test_the_command_reads_facts_and_writes_the_result() -> None:
    source = Source()
    code, [line] = await command(source, QUIET_HOST.model_dump_json())
    result = Result.model_validate_json(line)
    assert (code, source.asked) == (0, [state().checked_at])
    codes = [alert.code for alert in result.state.alerts]
    assert codes == [Code.LOGIN_FAILURES, Code.AUDIT_CHAIN_MISMATCH]
    assert result.state.keys == "unlocked"


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("{}", None),
        ("not json", None),
        ('{"egress_denied": 0, "reconciled": true, "more": 1}', None),
        (QUIET_HOST.model_dump_json(), OperationalError("PFCANARY", {}, OSError())),
    ],
)
async def test_a_failed_check_is_an_exit_code(text: str, error: Exception | None) -> None:
    assert await command(Source(error), text) == (1, [])


async def test_the_owner_sees_alerts_and_counters(site: Site, tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    assert load_state(path) is None
    settings = site.app.state.settings.model_copy(update={"alerts_file": path})
    site.app.state.settings = settings
    reply = (await site.browser.get("/admin/health")).json()
    assert reply["alerts"] == {"checked_at": None, "stale": True, "worst": None, "items": []}

    alert = Alert(code=Code.DISK_FULL, severity="critical", detail="90% used", since=NOW)
    now = site.world.clock.now()
    path.write_text(
        State(checked_at=now, keys="unlocked", alerts=[alert]).model_dump_json(), encoding="utf-8"
    )
    reply = (await site.browser.get("/admin/health")).json()
    assert (reply["alerts"]["stale"], reply["alerts"]["worst"]) == (False, "critical")
    assert reply["alerts"]["items"][0]["code"] == "DISK_FULL"
    keys = reply["keys"]
    assert (keys["state"], keys["unlock_mode"]) == ("unlocked", "unattended")
    assert {item["kind"] for item in keys["counters"]} == {"DEK_GLOBAL", "K_AUDIT"}
    assert all(item["uses"] < item["limit"] for item in keys["counters"])

    path.write_text(json.dumps({"alerts": "damaged"}), encoding="utf-8")
    assert (await site.browser.get("/admin/health")).json()["alerts"]["stale"] is True
    site.world.set_user(role="user")
    assert (await site.browser.get("/admin/health")).status_code == 403
