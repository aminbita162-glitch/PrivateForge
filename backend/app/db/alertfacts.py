"""Events that the alert rules count (Phase 15 D3). Reads numbers only, as pf_app."""

from __future__ import annotations

from datetime import datetime
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.db.models import metadata
from app.services.audit import Action
from app.services.observability.alerts import WINDOW, Events
from app.services.operations.model import OPEN, VALID_FOR
from app.services.providers.base import ErrorCode

_AUDIT: Final = metadata.tables["audit_log"]
_MESSAGES: Final = metadata.tables["messages"]
_OPERATIONS: Final = metadata.tables["pending_operations"]


async def _actions(conn: AsyncConnection, since: datetime, *actions: Action) -> int:
    query = (
        select(func.count())
        .select_from(_AUDIT)
        .where(_AUDIT.c.ts > since, _AUDIT.c.action.in_([action.value for action in actions]))
    )
    return int((await conn.execute(query)).scalar_one())


class SqlAlertFacts:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def events(self, now: datetime, last_check: datetime | None) -> Events:
        """Counts of the window; unlocks since the last check (none before the first one)."""
        start = now - WINDOW
        refused = (
            select(func.count())
            .select_from(_MESSAGES)
            .where(
                _MESSAGES.c.completed_at > start,
                _MESSAGES.c.error_code == ErrorCode.PROVIDER_AUTH.value,
            )
        )
        waiting = (
            select(func.count())
            .select_from(_OPERATIONS)
            .where(
                _OPERATIONS.c.state.in_([state.value for state in OPEN]),
                _OPERATIONS.c.executes_at > now - VALID_FOR,
            )
        )
        async with self._engine.connect() as conn:
            return Events(
                login_failures=await _actions(
                    conn, start, Action.LOGIN_FAILURE, Action.REAUTH_FAILURE
                ),
                lockouts=await _actions(conn, start, Action.LOCKOUT),
                policy_violations=await _actions(conn, start, Action.POLICY_VIOLATION),
                provider_auth_errors=int((await conn.execute(refused)).scalar_one()),
                unlocks=await _actions(conn, last_check or now, Action.KEYS_UNLOCKED),
                operations_open=int((await conn.execute(waiting)).scalar_one()),
                break_glass=await _actions(conn, start, Action.BREAK_GLASS_USED),
            )
