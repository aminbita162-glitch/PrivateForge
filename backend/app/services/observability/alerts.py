"""The alert rules (Phase 15 D3, DEV-2): facts in, alerts out.

scripts/alerts.sh collects the facts of the host, `pfctl alerts check` adds those of the
database and the backend, and the result goes into run/alerts/state.json, from where the
backend shows it. Facts are numbers and fixed words, so an alert can never carry content.

A fact that could not be measured is None. That is an alert of its own (SOURCE_UNAVAILABLE):
silence must never mean that nobody looked.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.usage.budget import TRIP_HONEYTOKEN

#: Events are counted over this window, so an alert ends when it was quiet for so long.
WINDOW: Final = timedelta(hours=1)
#: Denied requests at the egress gateway within the window.
EGRESS_DENIED_LIMIT: Final = 10
LOGIN_FAILURE_LIMIT: Final = 5
BUDGET_WARNING: Final = 0.8
DISK_LIMIT: Final = 0.85
#: The key service refuses at 1.0 (C3).
KEY_USES_LIMIT: Final = 0.8
BACKUP_AGE: Final = timedelta(hours=26)
DRILL_AGE: Final = timedelta(days=35)
#: scripts/alerts.sh runs every ten minutes; an older result is shown as outdated.
STALE_AFTER: Final = timedelta(minutes=30)

Severity = Literal["warning", "critical"]
KeyState = Literal["locked", "unlocked"]


class Code(StrEnum):
    EGRESS_DENIED = "EGRESS_DENIED"
    LOGIN_FAILURES = "LOGIN_FAILURES"
    POLICY_MISMATCH = "POLICY_MISMATCH"
    PROVIDER_AUTH = "PROVIDER_AUTH"
    BUDGET_80 = "BUDGET_80"
    BUDGET_100 = "BUDGET_100"
    DISK_FULL = "DISK_FULL"
    BACKUP_FAILED = "BACKUP_FAILED"
    RESTORE_DRILL_FAILED = "RESTORE_DRILL_FAILED"
    AUDIT_CHAIN_MISMATCH = "AUDIT_CHAIN_MISMATCH"
    RECONCILIATION_MISMATCH = "RECONCILIATION_MISMATCH"
    HONEYTOKEN_FAILED = "HONEYTOKEN_FAILED"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    KEY_USES_HIGH = "KEY_USES_HIGH"
    KEYS_CHANGED = "KEYS_CHANGED"
    OPERATION_WAITING = "OPERATION_WAITING"
    BREAK_GLASS = "BREAK_GLASS"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Outcome(_Model):
    """Last run of a job of the host, such as the backup."""

    ok: bool
    at: datetime


class Alert(_Model):
    code: Code
    severity: Severity
    #: Numbers and fixed words, for people.
    detail: str = Field(max_length=200)
    since: datetime | None = None


class State(_Model):
    """Content of run/alerts/state.json."""

    checked_at: datetime
    keys: KeyState | None
    alerts: list[Alert]


class HostFacts(_Model):
    """What only the host can see."""

    egress_denied: int | None
    reconciled: bool | None
    #: Missing until scripts/backup/init.sh and scripts/restore_drill.sh ran for the first time;
    #: that is no alert here. The application warns until the escrow is confirmed.
    backup: Outcome | None = None
    restore_drill: Outcome | None = None
    previous: State | None = None


class Events(_Model):
    """What the database recorded within the window."""

    login_failures: int = 0
    lockouts: int = 0
    policy_violations: int = 0
    provider_auth_errors: int = 0
    #: Unlocks since the last check.
    unlocks: int = 0
    #: Operations of dual control that can still be cancelled, whenever they were requested.
    operations_open: int = 0
    break_glass: int = 0


class Facts(_Model):
    now: datetime
    host: HostFacts
    events: Events
    #: Used part by window.
    budget: dict[str, float]
    trips: list[str]
    disk_used: float | None
    #: Highest used part of an active key.
    key_uses: float | None
    keys: KeyState | None
    #: Chain => intact; None while a chain cannot be verified.
    chains: dict[str, bool | None]


type Finding = tuple[Severity, str] | None


def _egress(facts: Facts) -> Finding:
    count = facts.host.egress_denied or 0
    return ("critical", f"{count} denied in 1 h") if count >= EGRESS_DENIED_LIMIT else None


def _logins(facts: Facts) -> Finding:
    failures, lockouts = facts.events.login_failures, facts.events.lockouts
    if failures < LOGIN_FAILURE_LIMIT and not lockouts:
        return None
    return "warning", f"{failures} failures, {lockouts} lockouts in 1 h"


def _policy(facts: Facts) -> Finding:
    count = facts.events.policy_violations
    return ("critical", f"{count} refused sends in 1 h") if count else None


def _provider(facts: Facts) -> Finding:
    count = facts.events.provider_auth_errors
    return ("critical", f"{count} answers refused in 1 h") if count else None


def _budget(low: float, high: float, severity: Severity) -> Callable[[Facts], Finding]:
    def rule(facts: Facts) -> Finding:
        used = {name: part for name, part in facts.budget.items() if low <= part < high}
        detail = ", ".join(f"{name} {part:.0%}" for name, part in sorted(used.items()))
        return (severity, detail) if used else None

    return rule


def _disk(facts: Facts) -> Finding:
    used = facts.disk_used or 0.0
    return ("critical", f"{used:.0%} used") if used > DISK_LIMIT else None


def _job(name: Literal["backup", "restore_drill"], age: timedelta) -> Callable[[Facts], Finding]:
    def rule(facts: Facts) -> Finding:
        last: Outcome | None = getattr(facts.host, name)
        if last is None:
            return None
        if not last.ok:
            return "critical", "the last run failed"
        hours = int((facts.now - last.at) / timedelta(hours=1))
        return ("critical", f"last success {hours} h ago") if facts.now - last.at > age else None

    return rule


def _chains(facts: Facts) -> Finding:
    broken = sorted(name for name, intact in facts.chains.items() if intact is False)
    return ("critical", ", ".join(broken)) if broken else None


def _reconciliation(facts: Facts) -> Finding:
    if facts.host.reconciled is not False:
        return None
    return "critical", "tunnels and audit rows differ"


def _honeytoken(facts: Facts) -> Finding:
    if TRIP_HONEYTOKEN not in facts.trips:
        return None
    return "critical", "a decoy left its place; external sends are stopped"


def _circuit(facts: Facts) -> Finding:
    return ("critical", ", ".join(sorted(facts.trips))[:200]) if facts.trips else None


def _key_uses(facts: Facts) -> Finding:
    used = facts.key_uses or 0.0
    return ("critical", f"{used:.0%} of the limit") if used >= KEY_USES_LIMIT else None


def _keys(facts: Facts) -> Finding:
    """A lock, an unlock or a restart since the last check."""
    previous = facts.host.previous
    if previous is None or facts.keys is None or previous.keys is None:
        return None
    if previous.keys != facts.keys:
        return "warning", f"{previous.keys} -> {facts.keys}"
    return ("warning", f"unlocked {facts.events.unlocks} times") if facts.events.unlocks else None


def _operations(facts: Facts) -> Finding:
    """The owner must hear of a request that was not his own while it can be cancelled."""
    count = facts.events.operations_open
    return ("warning", f"{count} waiting; cancel what you did not request") if count else None


def _break_glass(facts: Facts) -> Finding:
    count = facts.events.break_glass
    return ("critical", f"{count} used in 1 h") if count else None


def _sources(facts: Facts) -> Finding:
    measured = {
        "backend": facts.keys,
        "disk": facts.disk_used,
        "egress log": facts.host.egress_denied,
        "reconciliation": facts.host.reconciled,
        **({} if facts.keys != "unlocked" else {"key uses": facts.key_uses, **facts.chains}),
    }
    missing = sorted(name for name, value in measured.items() if value is None)
    return ("warning", "not measured: " + ", ".join(missing)) if missing else None


RULES: Final[Mapping[Code, Callable[[Facts], Finding]]] = {
    Code.EGRESS_DENIED: _egress,
    Code.LOGIN_FAILURES: _logins,
    Code.POLICY_MISMATCH: _policy,
    Code.PROVIDER_AUTH: _provider,
    Code.BUDGET_80: _budget(BUDGET_WARNING, 1.0, "warning"),
    Code.BUDGET_100: _budget(1.0, float("inf"), "critical"),
    Code.DISK_FULL: _disk,
    Code.BACKUP_FAILED: _job("backup", BACKUP_AGE),
    Code.RESTORE_DRILL_FAILED: _job("restore_drill", DRILL_AGE),
    Code.AUDIT_CHAIN_MISMATCH: _chains,
    Code.RECONCILIATION_MISMATCH: _reconciliation,
    Code.HONEYTOKEN_FAILED: _honeytoken,
    Code.CIRCUIT_OPEN: _circuit,
    Code.KEY_USES_HIGH: _key_uses,
    Code.KEYS_CHANGED: _keys,
    Code.OPERATION_WAITING: _operations,
    Code.BREAK_GLASS: _break_glass,
    Code.SOURCE_UNAVAILABLE: _sources,
}


class Result(_Model):
    """Answer of `pfctl alerts check`."""

    state: State
    #: Not there at the last check: these are reported to the owner.
    raised: list[Alert]
    #: Over since the last check.
    cleared: list[Code]


def evaluate(facts: Facts) -> Result:
    previous = facts.host.previous
    known = {} if previous is None else {alert.code: alert for alert in previous.alerts}
    alerts: list[Alert] = []
    for code, rule in RULES.items():
        finding = rule(facts)
        if finding is not None:
            since = known[code].since if code in known else facts.now
            alerts.append(Alert(code=code, severity=finding[0], detail=finding[1], since=since))
    active = {alert.code for alert in alerts}
    return Result(
        state=State(checked_at=facts.now, keys=facts.keys, alerts=alerts),
        raised=[alert for alert in alerts if alert.code not in known],
        cleared=[code for code in known if code not in active],
    )


def is_stale(state: State | None, now: datetime) -> bool:
    return state is None or now - state.checked_at > STALE_AFTER


def worst(alerts: Sequence[Alert]) -> Severity | None:
    if not alerts:
        return None
    return "critical" if any(alert.severity == "critical" for alert in alerts) else "warning"
