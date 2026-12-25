"""Collects the facts for the alert rules and reads their result (Phase 15 D3).

`pfctl alerts check` runs beside the backend and asks it for its numbers: only that process knows
whether its keys are loaded and whether the chains were intact at the last verification.
"""

from __future__ import annotations

import http.client
import re
from collections.abc import Mapping
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Final, Protocol

from pydantic import ValidationError

from app.services.audit import CHAIN_AUDIT_LOG
from app.services.observability.alerts import Events, Facts, HostFacts, KeyState, State
from app.services.privacy.attestation import CHAIN_EGRESS
from app.services.usage.budget import BudgetStatus

METRICS_ADDRESS: Final = ("127.0.0.1", 8000)
METRICS_TIMEOUT_S: Final = 5.0
_MAX_BYTES: Final = 1 << 20
_SAMPLE: Final = re.compile(
    r"^(?P<name>[a-z_]+(?:\{[^}]*\})?) (?P<value>[0-9.e+-]+)$", re.MULTILINE
)
_CHAINS: Final = (CHAIN_AUDIT_LOG, CHAIN_EGRESS)


class EventSource(Protocol):
    async def events(self, now: datetime, last_check: datetime | None) -> Events: ...


def fetch_metrics(address: tuple[str, int] = METRICS_ADDRESS) -> str | None:
    """The text of /metrics; None when the backend does not answer."""
    connection = http.client.HTTPConnection(*address, timeout=METRICS_TIMEOUT_S)
    try:
        connection.request("GET", "/metrics")
        reply = connection.getresponse()
        text = reply.read(_MAX_BYTES).decode("ascii", "replace")
        return text if reply.status == HTTPStatus.OK else None
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def parse_metrics(text: str) -> dict[str, float]:
    return {found["name"]: float(found["value"]) for found in _SAMPLE.finditer(text)}


def _key_state(numbers: Mapping[str, float]) -> KeyState | None:
    value = numbers.get("pf_keys_unlocked")
    if value is None:
        return None
    return "unlocked" if value else "locked"


def _chain(numbers: Mapping[str, float], name: str) -> bool | None:
    value = numbers.get(f'pf_audit_chain_intact{{chain="{name}"}}')
    return None if value is None else bool(value)


def assemble(
    now: datetime, host: HostFacts, events: Events, budget: BudgetStatus, metrics: str | None
) -> Facts:
    numbers = {} if metrics is None else parse_metrics(metrics)
    uses = [value for name, value in numbers.items() if name.startswith("pf_key_used_ratio{")]
    return Facts(
        now=now,
        host=host,
        events=events,
        budget={row.window: float(row.used) for row in budget.windows},
        trips=budget.trips,
        disk_used=numbers.get("pf_disk_used_ratio"),
        key_uses=max(uses, default=None),
        keys=_key_state(numbers),
        chains={name: _chain(numbers, name) for name in _CHAINS},
    )


def load_state(path: Path) -> State | None:
    """The result of the last check; None without one, or when the file is damaged."""
    try:
        return State.model_validate_json(path.read_bytes()[:_MAX_BYTES])
    except (OSError, ValidationError):
        return None
