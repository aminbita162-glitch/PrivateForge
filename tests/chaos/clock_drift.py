"""CH-9 on the real database: the clock of the host is wrong or gets corrected.

Fed to the backend container by tests/chaos/chaos_test.sh. The container cannot change its clock,
so the services get a clock that this script moves (ADD-21). Prints one PASS line or fails.
"""

from __future__ import annotations

import asyncio
import secrets
import sys
from datetime import UTC, datetime
from typing import Final

from app.core.clock import FrozenClock
from app.core.config import Settings
from app.db.authstore import SqlAuthStore
from app.db.engine import create_db_engine
from app.db.uuid7 import new_id
from app.services.auth import totp
from app.services.auth.sessions import SessionManager
from app.services.auth.store import UserRecord
from app.services.auth.tokens import ClientInfo

#: Seconds the clock is moved, and whether a session that was just used still works.
DRIFTS: Final = ((30, True), (-30, True), (31 * 60, False), (-3600, False), (-8 * 86400, False))
CLIENT: Final = ClientInfo(ip_hash=b"i" * 32, ua_hash=b"u" * 32)


def require(condition: object, message: str) -> None:
    if not condition:
        sys.exit(f"FAIL CH-9: {message}")


async def sessions() -> None:
    settings = Settings()
    engine = create_db_engine(settings)
    clock = FrozenClock(datetime.now(UTC))
    store = SqlAuthStore(engine, clock)
    manager = SessionManager(store, clock, new_id)
    user = UserRecord(
        id=(user_id := new_id()),
        email=f"u{user_id.hex}@test.invalid",
        password_hash=secrets.token_hex(16),
        must_change_password=False,
        totp_secret_enc=None,
        totp_enabled=True,
        totp_last_step=0,
        role="owner",
        is_active=True,
    )
    async with store.begin() as tx:
        await tx.insert_user(user)
    for seconds, works in DRIFTS:
        async with store.begin() as tx:
            principal = await manager.create(tx, user, CLIENT)
        clock.drift(seconds)
        token = principal.new_token or ""
        valid = await manager.resolve(token, CLIENT) is not None
        require(valid is works, f"session after {seconds} s: valid={valid}")
        clock.drift(-seconds)
    await engine.dispose()


def codes() -> None:
    secret, now = totp.new_secret(), datetime.now(UTC)
    clock = FrozenClock(now)
    step = totp.step_at(now)
    code = totp.code_at(secret, step)
    require(totp.matching_step(secret, code, clock.now(), 0) == step, "a right clock")
    for seconds in (90, -90, 3600, -3600):
        clock.drift(seconds)
        require(totp.matching_step(secret, code, clock.now(), 0) is None, f"code at {seconds} s")
        clock.drift(-seconds)
    # Set back by an hour: the codes of that hour were used or are older than the last one.
    clock.drift(-3600)
    old = totp.code_at(secret, totp.step_at(clock.now()))
    require(totp.matching_step(secret, old, clock.now(), step) is None, "a code of the past")


if __name__ == "__main__":
    codes()
    asyncio.run(sessions())
    sys.stdout.write("PASS CH-9: wrong clocks end sessions and refuse codes, small ones do not\n")
