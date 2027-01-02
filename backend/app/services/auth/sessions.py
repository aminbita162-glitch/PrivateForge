"""Server-side sessions (C4): creation, resolution, expiry and token rotation.

The session row keeps its id for its whole life; rotation replaces only the token hash.
The replaced token stays usable for GRACE_S through an in-memory table (one process,
DEV-5), so parallel requests that already left the browser do not fail. A request that
arrives with a replaced token never gets a new cookie and never carries a re-auth.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final

from app.core.clock import Clock
from app.services.auth.store import AuthStore, AuthTx, SessionRecord, UserRecord
from app.services.auth.tokens import ClientInfo, new_csrf_seed, new_token, token_hash

IDLE: Final = timedelta(minutes=30)
ABSOLUTE: Final = timedelta(days=7)
ROTATE_EVERY: Final = timedelta(minutes=15)
GRACE_S: Final = 30.0


@dataclass(frozen=True)
class Principal:
    """Who is calling, resolved from the session cookie."""

    user: UserRecord
    session: SessionRecord
    client: ClientInfo
    #: Set when this request rotated the token; the response must carry it.
    new_token: str | None = None
    #: True when the request used a token that was replaced within the grace period.
    grace: bool = False


@dataclass
class SessionUsage:
    expires_at: datetime
    tokens_in: int = 0
    tokens_out: int = 0

    def add(self, tokens_in: int, tokens_out: int) -> None:
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out


class SessionManager:
    def __init__(self, store: AuthStore, clock: Clock, new_id: Callable[[], uuid.UUID]) -> None:
        self._store = store
        self._clock = clock
        self._new_id = new_id
        self._grace: dict[bytes, tuple[uuid.UUID, float]] = {}
        self._rotated_at: dict[uuid.UUID, datetime] = {}
        self._usage: dict[uuid.UUID, SessionUsage] = {}

    def track_usage(self, session: SessionRecord) -> Callable[[int, int], None]:
        usage = self._usage.setdefault(session.id, SessionUsage(session.abs_expires_at))
        return usage.add

    def token_usage(self, session_id: uuid.UUID) -> tuple[int, int]:
        usage = self._usage.get(session_id)
        return (0, 0) if usage is None else (usage.tokens_in, usage.tokens_out)

    async def create(self, tx: AuthTx, user: UserRecord, client: ClientInfo) -> Principal:
        """New session with a fresh token (login)."""
        now = self._clock.now()
        token = new_token()
        session = SessionRecord(
            id=self._new_id(),
            user_id=user.id,
            token_hash=token_hash(token),
            csrf_seed=new_csrf_seed(),
            ip_hash=client.ip_hash,
            ua_hash=client.ua_hash,
            created_at=now,
            last_seen_at=now,
            idle_expires_at=now + IDLE,
            abs_expires_at=now + ABSOLUTE,
        )
        await tx.insert_session(session)
        return Principal(user=user, session=session, client=client, new_token=token)

    async def resolve(self, token: str, client: ClientInfo) -> Principal | None:
        """The active session of a cookie value, or None. Extends the idle expiry."""
        now = self._clock.now()
        presented = token_hash(token)
        async with self._store.begin() as tx:
            session = await tx.session_by_hash(presented)
            grace = session is None
            if session is None:
                session = await self._graced(tx, presented)
            if session is None or not session.active(now):
                return None
            user = await tx.user_by_id(session.user_id)
            if user is None or not user.is_active:
                return None
            idle = min(now + IDLE, session.abs_expires_at)
            await tx.update_session(session.id, {"last_seen_at": now, "idle_expires_at": idle})
            session = replace(session, last_seen_at=now, idle_expires_at=idle)
            fresh: str | None = None
            if not grace and now - self._rotated(session) >= ROTATE_EVERY:
                fresh = await self.rotate(tx, session)
        if fresh is not None:
            self._rotated_at[session.id] = now
            session = replace(session, token_hash=token_hash(fresh))
        return Principal(user=user, session=session, client=client, new_token=fresh, grace=grace)

    async def rotate(self, tx: AuthTx, session: SessionRecord) -> str | None:
        """Replace the token; None when a parallel request already did."""
        token = new_token()
        self._prune()
        self._grace[session.token_hash] = (session.id, self._clock.monotonic() + GRACE_S)
        if not await tx.rotate_session(session.id, session.token_hash, token_hash(token)):
            return None
        return token

    def mark_rotated(self, session_id: uuid.UUID) -> None:
        self._rotated_at[session_id] = self._clock.now()

    def forget(self, session_id: uuid.UUID) -> None:
        """Drop the in-memory state of a revoked session."""
        self._rotated_at.pop(session_id, None)
        self._usage.pop(session_id, None)
        for key, (owner, _) in list(self._grace.items()):
            if owner == session_id:
                del self._grace[key]

    def _rotated(self, session: SessionRecord) -> datetime:
        return self._rotated_at.get(session.id, session.created_at)

    async def _graced(self, tx: AuthTx, presented: bytes) -> SessionRecord | None:
        entry = self._grace.get(presented)
        if entry is None or self._clock.monotonic() >= entry[1]:
            return None
        return await tx.session_by_id(entry[0])

    def _prune(self) -> None:
        """Remove expired grace entries and rotation times of sessions past their life."""
        monotonic = self._clock.monotonic()
        for key, (_, until) in list(self._grace.items()):
            if monotonic >= until:
                del self._grace[key]
        now = self._clock.now()
        for session_id, usage in list(self._usage.items()):
            if usage.expires_at <= now:
                del self._usage[session_id]
        oldest = now - ABSOLUTE
        for session_id, rotated in list(self._rotated_at.items()):
            if rotated < oldest:
                del self._rotated_at[session_id]
