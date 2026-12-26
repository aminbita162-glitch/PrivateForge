"""Dual-Control Lite (ADR-017, Phase 16 D5): the state machine.

    PENDING --24 h, signature of the offline key--> AUTHORIZED --claim--> EXECUTED
       |                                                |
       +--------------- cancel, 7 days -----------------+--> CANCELLED, EXPIRED

A claim happens before the work starts, so an authorization is good for one attempt. Work of the
host (pfctl, the backup scripts) claims the same way. Break-glass skips cooldown and signature; it
exists only in pfctl, needs the KEK, and the web application refuses what it created.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from app.core.clock import Clock
from app.core.crypto.compare import secure_compare
from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent, AuditSink
from app.services.operations.minisign import PublicKey, SignatureError
from app.services.operations.model import (
    COOLDOWN,
    NONCE_BYTES,
    OPEN,
    PHRASES,
    Kind,
    OperationRecord,
    OperationStore,
    Params,
    State,
    params_hash,
)
from app.services.usersettings import UserSettingsService

#: Rows of the list; finished ones are history, the audit log has all of them.
LIST_LIMIT: Final = 50
#: What is stored on paper is not right any more after these.
_ESCROW_CHANGES: Final = frozenset({Kind.KEK_ROTATION, Kind.ESCROW_REGENERATION})


@dataclass(frozen=True)
class DualControl:
    store: OperationStore
    settings: UserSettingsService
    audit: AuditSink
    clock: Clock
    new_id: Callable[[], uuid.UUID]

    # -- offline key -----------------------------------------------------------

    async def public_key(self, user_id: uuid.UUID) -> PublicKey | None:
        text = await self.settings.offline_key(user_id)
        return None if text is None else PublicKey.parse(text)

    # -- requests --------------------------------------------------------------

    async def request(
        self, user_id: uuid.UUID, kind: Kind, params: Params, confirmation: str
    ) -> OperationRecord:
        """Start the cooldown. Without an offline key nobody could ever finish it."""
        if confirmation != PHRASES[kind]:
            raise ApiError(422, "CONFIRMATION_WRONG")
        if await self.public_key(user_id) is None:
            raise ApiError(409, "OFFLINE_KEY_MISSING")
        await self.expire()
        now = self.clock.now()
        row = OperationRecord(
            id=self.new_id(),
            kind=kind.value,
            requested_at=now,
            executes_at=now + COOLDOWN,
            state=State.PENDING.value,
            nonce=os.urandom(NONCE_BYTES),
            signature=None,
            requested_by=user_id,
            params_hash=params_hash(kind, params),
        )
        if not await self.store.insert(row, _event(Action.OPERATION_REQUESTED, row, user_id)):
            raise ApiError(409, "OPERATION_OPEN")
        return row

    async def all(self) -> list[OperationRecord]:
        await self.expire()
        return await self.store.operations(LIST_LIMIT)

    async def expire(self) -> None:
        for row in await self.store.operations(LIST_LIMIT):
            if State(row.state) in OPEN and self.clock.now() >= row.expires_at:
                event = _event(Action.OPERATION_EXPIRED, row, None)
                await self.store.move(row.id, State(row.state), State.EXPIRED, event)

    async def _open(self, operation_id: uuid.UUID, *states: State) -> OperationRecord:
        await self.expire()
        row = await self.store.operation(operation_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND")
        if State(row.state) not in states:
            raise ApiError(409, "OPERATION_STATE", details={"state": row.state})
        return row

    async def cancel(self, operation_id: uuid.UUID, actor: uuid.UUID | None) -> None:
        row = await self._open(operation_id, *OPEN)
        event = _event(Action.OPERATION_CANCELLED, row, actor)
        if not await self.store.move(row.id, State(row.state), State.CANCELLED, event):
            raise ApiError(409, "OPERATION_STATE")

    # -- authorization ---------------------------------------------------------

    async def _check(self, row: OperationRecord, params: Params, signature: str) -> None:
        if not secure_compare(params_hash(Kind(row.kind), params), row.params_hash):
            raise ApiError(409, "PARAMS_MISMATCH")
        key = None if row.requested_by is None else await self.public_key(row.requested_by)
        if key is None:
            raise ApiError(409, "OFFLINE_KEY_MISSING")
        try:
            key.verify(row.message, signature)
        except SignatureError:
            raise ApiError(403, "SIGNATURE_INVALID") from None

    async def authorize(
        self, operation_id: uuid.UUID, params: Params, signature: str, actor: uuid.UUID | None
    ) -> OperationRecord:
        """After the cooldown, with the signature over exactly this operation."""
        row = await self._open(operation_id, State.PENDING)
        if self.clock.now() < row.executes_at:
            details = {"executes_at": row.executes_at.isoformat()}
            raise ApiError(409, "COOLDOWN_ACTIVE", details=details)
        try:
            await self._check(row, params, signature)
        except ApiError:
            await self.audit.append(_event(Action.OPERATION_REJECTED, row, actor))
            raise
        event = _event(Action.OPERATION_AUTHORIZED, row, actor)
        moved = await self.store.move(
            row.id, State.PENDING, State.AUTHORIZED, event, signature.encode("utf-8")
        )
        if not moved:
            raise ApiError(409, "OPERATION_STATE")
        return row

    async def claim(
        self,
        operation_id: uuid.UUID,
        kind: Kind,
        params: Params,
        *,
        actor: uuid.UUID | None = None,
        host: bool = False,
    ) -> OperationRecord:
        """Spend an authorization. Whoever gets an answer may do the work, once.

        The stored signature is checked again: a row that somebody only marked as AUTHORIZED is
        worth nothing. A row without one comes from break-glass and works on the host only.
        """
        row = await self._open(operation_id, State.AUTHORIZED)
        if row.kind != kind.value:
            raise ApiError(409, "OPERATION_KIND")
        if row.signature is not None:
            await self._check(row, params, row.signature.decode("utf-8"))
        elif not host:
            raise ApiError(403, "SIGNATURE_INVALID")
        elif not secure_compare(params_hash(kind, params), row.params_hash):
            raise ApiError(409, "PARAMS_MISMATCH")
        event = _event(Action.OPERATION_EXECUTED, row, actor)
        if not await self.store.move(row.id, State.AUTHORIZED, State.EXECUTED, event):
            raise ApiError(409, "OPERATION_STATE")
        if kind in _ESCROW_CHANGES and row.requested_by is not None:
            await self.settings.forget_escrow(row.requested_by)
        return row

    async def executed(self, operation_id: uuid.UUID, kind: Kind, params: Params) -> bool:
        """Whether exactly this was approved and carried out (backup policy of the host)."""
        row = await self.store.operation(operation_id)
        return (
            row is not None
            and (row.kind, row.state) == (kind.value, State.EXECUTED.value)
            and secure_compare(params_hash(kind, params), row.params_hash)
        )

    async def break_glass(
        self, owner: uuid.UUID | None, kind: Kind, params: Params, confirmation: str
    ) -> OperationRecord:
        """An authorization without waiting. The caller has proven the KEK (pfctl)."""
        if confirmation != PHRASES[kind]:
            raise ApiError(422, "CONFIRMATION_WRONG")
        await self.expire()
        now = self.clock.now()
        row = OperationRecord(
            id=self.new_id(),
            kind=kind.value,
            requested_at=now,
            executes_at=now,
            state=State.AUTHORIZED.value,
            nonce=os.urandom(NONCE_BYTES),
            signature=None,
            requested_by=owner,
            params_hash=params_hash(kind, params),
        )
        if not await self.store.insert(row, _event(Action.BREAK_GLASS_USED, row, None)):
            raise ApiError(409, "OPERATION_OPEN")
        return row


def _event(action: Action, row: OperationRecord, actor: uuid.UUID | None) -> AuditEvent:
    return AuditEvent(action, actor=actor, target=f"{row.kind}:{row.id}")
