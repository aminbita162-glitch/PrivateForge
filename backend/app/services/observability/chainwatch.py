"""Repeated verification of the audit chains inside the backend (Phase 15 D3).

Only this process always has the key of the egress attestations: with attended unlock no script
could ask for it. The result is a metric and an input of the alerts.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Final

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.crypto.aead import CryptoError
from app.core.timing import Sleep

INTERVAL_S: Final = 600.0
#: Wait for the keys after a start, or for a database that came back.
RETRY_S: Final = 15.0

type Check = Callable[[], Awaitable[bool]]

log = structlog.get_logger("app.audit")


class ChainWatch:
    def __init__(self, checks: Mapping[str, Check], unlocked: Callable[[], bool]) -> None:
        self._checks = checks
        self._unlocked = unlocked
        #: Chain name => intact; a chain that was not verified yet is missing.
        self.intact: dict[str, bool] = {}

    async def check(self) -> bool:
        """Verify now; False when nothing could be verified."""
        if not self._unlocked():
            return False
        for name, verify in self._checks.items():
            try:
                intact = await verify()
            except (SQLAlchemyError, CryptoError, OSError) as exc:
                self.intact.pop(name, None)
                log.warning("audit.chain_unverified", chain=name, error_type=type(exc).__name__)
                return False
            self.intact[name] = intact
            if not intact:
                log.critical("audit.chain_broken", chain=name)
        return True

    async def run(self, sleep: Sleep) -> None:
        while True:
            await sleep(INTERVAL_S if await self.check() else RETRY_S)
