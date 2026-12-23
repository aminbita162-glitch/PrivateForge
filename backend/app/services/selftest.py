"""Startup self-test (ADD-09, B7): facts that must hold before anything may be sent outside.

Checks: no direct internet route, the egress proxy answers (only when the external provider is
enabled), TLS on the database connection, KEK loaded. Everything must be "ok" before a send:
any other result locks the external providers; local operation continues.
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


async def proxy_reachable(address: str) -> bool:
    """True when the egress proxy accepts a TCP connection; nothing is sent."""
    host, _, port = address.rpartition(":")
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_S):
            _, writer = await asyncio.open_connection(host, int(port))
    except (OSError, ValueError):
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
    #: Set when the external provider is enabled.
    proxy: Callable[[], Awaitable[bool]] | None = None
    _route: CheckResult = field(default="pending")

    async def boot(self) -> None:
        """The network check, once per start."""
        self._route = "failed" if await self.probe() else "ok"
        checks = await self.checks()
        failed = [name for name, result in checks.items() if result == "failed"]
        (log.warning if failed else log.info)("selftest.finished", failed=failed)

    async def _proxy_path(self) -> CheckResult:
        if self.proxy is None:
            return "disabled"
        return "ok" if await self.proxy() else "failed"

    async def external_ready(self) -> bool:
        """Asked before every external send."""
        return all(result == "ok" for result in (await self.checks()).values())

    async def checks(self) -> dict[str, CheckResult]:
        return {
            "no_direct_route": self._route,
            "proxy_path": await self._proxy_path(),
            "db_tls": "ok" if await self.db_tls() else "failed",
            "kek": "ok" if self.unlocked() else "failed",
        }
