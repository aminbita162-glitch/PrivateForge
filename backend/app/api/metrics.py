"""GET /metrics for the internal network (Phase 15 D2).

Caddy answers 404 for this path. A request that came through a proxy is refused here as well, so
a mistake in the proxy configuration does not publish the numbers.
"""

from __future__ import annotations

import shutil
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Final

import structlog
from fastapi import APIRouter, Request, Response
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import State

from app.core.config import Settings
from app.core.errors import ApiError
from app.core.metrics import CONTENT_TYPE, Reading
from app.services.files.store import JOB_ERROR, JOB_QUEUED, JOB_RUNNING
from app.services.observability.chainwatch import ChainWatch
from app.services.observability.metrics import AppMetrics
from app.services.usage.budget import (
    TRIP_BURN_RATE,
    TRIP_HONEYTOKEN,
    TRIP_LOOP,
    BudgetService,
)

METRICS_PATH: Final = "/metrics"
_PROXY_HEADERS: Final = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "via")
#: The worker writes a few kilobytes; a larger file is not its own.
_MAX_WORKER_BYTES: Final = 64 * 1024
_REASONS: Final = (TRIP_BURN_RATE, TRIP_LOOP, TRIP_HONEYTOKEN)
_JOB_STATES: Final = (JOB_QUEUED, JOB_RUNNING, JOB_ERROR)

type JobStates = Callable[[], Awaitable[dict[str, int]]]

router = APIRouter()
log = structlog.get_logger("app.metrics")


def _one(name: str, text: str, value: float) -> Reading:
    return Reading(name, text, ((value, {}),))


def disk_used(directory: Path) -> float | None:
    """Used part of the file system that holds the volumes, 0 to 1."""
    try:
        usage = shutil.disk_usage(directory)
    except OSError:
        return None
    return usage.used / usage.total if usage.total else None


def _process(state: State) -> Iterable[Reading]:
    settings: Settings = state.settings
    keys = state.key_manager.keys
    yield _one("pf_keys_unlocked", "1 while the keys are loaded.", state.key_manager.is_unlocked())
    uses = [] if keys is None else [item for item in keys.usage() if item.active]
    yield Reading(
        "pf_key_used_ratio",
        "Uses of an active key in relation to its limit.",
        tuple((item.uses / item.limit, {"kind": item.kind}) for item in uses),
    )
    if state.index is not None:
        yield _one("pf_index_bytes", "Size of the search index in memory.", state.index.size_bytes)
        yield _one("pf_index_entries", "Entries of the search index.", len(state.index))
    if state.chat is not None:
        yield _one("pf_active_streams", "Answers that are running.", state.chat.active_streams)
    used = disk_used(settings.files_dir)
    if used is not None:
        yield _one("pf_disk_used_ratio", "Used part of the disk with the volumes.", used)
    watch: ChainWatch | None = state.chainwatch
    if watch is not None:
        yield Reading(
            "pf_audit_chain_intact",
            "Result of the last verification.",
            tuple((float(ok), {"chain": name}) for name, ok in sorted(watch.intact.items())),
        )


async def _stored(state: State) -> Iterable[Reading]:
    """Readings that need the database."""
    found: list[Reading] = []
    states: JobStates | None = state.job_states
    if states is not None:
        jobs = await states()
        rows = tuple((float(jobs.get(name, 0)), {"state": name.lower()}) for name in _JOB_STATES)
        found.append(Reading("pf_jobs", "Jobs of the worker by state.", rows))
    budget: BudgetService | None = state.budget
    if budget is not None:
        status = await budget.status()
        known = {trip if trip in _REASONS else "other" for trip in status.trips}
        circuit = tuple((float(name in known), {"reason": name}) for name in (*_REASONS, "other"))
        found.append(
            Reading("pf_circuit_open", "1 while external sends are stopped, by reason.", circuit)
        )
        windows = tuple((float(row.used), {"window": row.window}) for row in status.windows)
        found.append(
            Reading("pf_budget_used_ratio", "Spent and reserved part of the budget.", windows)
        )
    return found


def _worker(path: Path) -> str:
    """The lines of the worker, or nothing while it has none."""
    try:
        content = path.read_bytes()[: _MAX_WORKER_BYTES + 1]
        return content.decode("ascii") if len(content) <= _MAX_WORKER_BYTES else ""
    except (OSError, UnicodeDecodeError):
        return ""


@router.get(METRICS_PATH, include_in_schema=False)
async def metrics(request: Request) -> Response:
    if any(name in request.headers for name in _PROXY_HEADERS):
        raise ApiError(404, "NOT_FOUND")
    state = request.app.state
    readings = list(_process(state))
    try:
        readings += await _stored(state)
        reachable = True
    except (SQLAlchemyError, OSError) as exc:
        log.warning("metrics.database_failed", error_type=type(exc).__name__)
        reachable = False
    readings.append(_one("pf_database_up", "1 when the database answered.", reachable))
    counted: AppMetrics = state.metrics
    text = counted.registry.render(readings) + _worker(state.settings.worker_metrics_file)
    return Response(text, media_type=CONTENT_TYPE, headers={"Cache-Control": "no-store"})
