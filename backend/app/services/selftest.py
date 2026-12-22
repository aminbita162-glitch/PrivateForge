"""Startup self-test (ADD-09, B7): facts that must hold before anything may be sent outside.

Checks: no direct internet route, TLS on the database connection, KEK loaded. The proxy path
is checked once external providers can be enabled (Phase 10). Any failure locks the external
providers; local operation continues.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Final, Literal

import structlog
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

CheckResult = Literal["ok", "failed", "pending", "disabled"]

#: A public address that must be unreachable from the backend.
PUBLIC_HOST: Final = "1.1.1.1"
PUBLIC_PORT: Final = 443
PROBE_TIMEOUT_S: Final = 3.0

log = structlog.get_logger("app.selftest")


async def direct_route_exists() -> bool:
    """True when a TCP connection to the internet works without the proxy."""
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_S):
            _, writer = await asyncio.open_connection(PUBLIC_HOST, PUBLIC_PORT)
    except OSError:  # includes TimeoutError
        return False
    writer.close()
    return True


async def database_uses_tls(engine: AsyncEngine | None) -> bool:
    if engine is None:
        return False
    try:
        async with engine.connect() as conn:
            query = text("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
            return (await conn.execute(query)).scalar() is True
    except (SQLAlchemyError, OSError):
        return False


@dataclass
class SelfTest:
    db_tls: Callable[[], Awaitable[bool]]
    unlocked: Callable[[], bool]
    probe: Callable[[], Awaitable[bool]] = direct_route_exists
    _route: CheckResult = field(default="pending")

    async def boot(self) -> None:
        """The network check, once per start."""
        self._route = "failed" if await self.probe() else "ok"
        checks = await self.checks()
        failed = [name for name, result in checks.items() if result == "failed"]
        (log.warning if failed else log.info)("selftest.finished", failed=failed)

    async def checks(self) -> dict[str, CheckResult]:
        return {
            "no_direct_route": self._route,
            "proxy_path": "disabled",
            "db_tls": "ok" if await self.db_tls() else "failed",
            "kek": "ok" if self.unlocked() else "failed",
        }
