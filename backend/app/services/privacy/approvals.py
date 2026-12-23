"""Approvals (C6, D3b): one decision of the user for one exact content.

PENDING -> APPROVED | REJECTED | EXPIRED, APPROVED -> CONSUMED | EXPIRED. An approval names a
message and the SHA-256 of the bytes that will leave, is valid for 15 minutes and works once.
Text needs no approval; images do.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Protocol

from app.core.clock import Clock
from app.core.errors import ApiError
from app.core.timing import Sleep, within
from app.services.router.policy import NeedsApprovalError

VALIDITY: Final = timedelta(minutes=15)


class ApprovalState(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CONSUMED = "CONSUMED"


@dataclass(frozen=True)
class Binding:
    """What an approval stands for; every part must match when it is used."""

    message_id: uuid.UUID
    file_id: uuid.UUID
    sha256: bytes


@dataclass(frozen=True)
class Approval:
    id: uuid.UUID
    binding: Binding
    state: ApprovalState
    expires_at: datetime
    decided_at: datetime | None = None


class ApprovalStore(Protocol):
    async def insert(self, approval: Approval) -> None: ...

    async def get(self, approval_id: uuid.UUID) -> Approval | None: ...

    async def of_message(self, message_id: uuid.UUID) -> list[Approval]:
        """The approvals that were asked for one answer, in the order of their creation."""
        ...

    async def decide(self, approval_id: uuid.UUID, state: ApprovalState, now: datetime) -> bool:
        """PENDING and not expired -> `state`; False when no row matched."""
        ...

    async def consume(self, bindings: Sequence[Binding], now: datetime) -> bool:
        """APPROVED, not expired and equal -> CONSUMED, for all bindings or for none."""
        ...


class ApprovalService:
    def __init__(self, store: ApprovalStore, clock: Clock, new_id: Callable[[], uuid.UUID]) -> None:
        self._store = store
        self._clock = clock
        self._new_id = new_id
        #: Streams that wait for a decision; the process is the only one (DEV-5).
        self._waiting: dict[uuid.UUID, asyncio.Event] = {}

    async def request(self, binding: Binding) -> Approval:
        expires_at = self._clock.now() + VALIDITY
        approval = Approval(self._new_id(), binding, ApprovalState.PENDING, expires_at)
        await self._store.insert(approval)
        return approval

    async def of_message(self, message_id: uuid.UUID) -> list[Approval]:
        return await self._store.of_message(message_id)

    async def outcome(self, approvals: Sequence[Approval], sleep: Sleep) -> ApprovalState:
        """Wait for the decisions: APPROVED when every one is, else the first other state."""
        for approval in approvals:
            decided = self._waiting.setdefault(approval.id, asyncio.Event())
            try:
                state = (await self.get(approval.id)).state
                if state is ApprovalState.PENDING:
                    left = (approval.expires_at - self._clock.now()).total_seconds()
                    await within(max(left, 0.0), decided, sleep)
                    state = (await self.get(approval.id)).state
            finally:
                del self._waiting[approval.id]
            if state is not ApprovalState.APPROVED:
                return state if state is ApprovalState.REJECTED else ApprovalState.EXPIRED
        return ApprovalState.APPROVED

    async def get(self, approval_id: uuid.UUID) -> Approval:
        """The approval; an open one past its time is shown as expired."""
        found = await self._store.get(approval_id)
        if found is None:
            raise ApiError(404, "NOT_FOUND")
        is_open = found.state in (ApprovalState.PENDING, ApprovalState.APPROVED)
        if is_open and found.expires_at <= self._clock.now():
            return replace(found, state=ApprovalState.EXPIRED)
        return found

    async def decide(self, approval_id: uuid.UUID, *, approve: bool) -> Approval:
        """One decision per approval; 409 when it was decided or has expired."""
        await self.get(approval_id)
        state = ApprovalState.APPROVED if approve else ApprovalState.REJECTED
        if not await self._store.decide(approval_id, state, self._clock.now()):
            raise ApiError(409, "APPROVAL_NOT_PENDING")
        if approval_id in self._waiting:
            self._waiting[approval_id].set()
        return await self.get(approval_id)

    async def consume(self, bindings: Sequence[Binding]) -> None:
        """Use the approvals of one send; anything missing refuses all of it."""
        if bindings and not await self._store.consume(bindings, self._clock.now()):
            raise NeedsApprovalError
