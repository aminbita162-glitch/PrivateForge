"""Message state machine (C6). Transitions happen only through transition().

The schema (C2) has no APPROVED status: an approval moves AWAITING_APPROVAL to QUEUED.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from enum import StrEnum
from typing import Final, Protocol


class Status(StrEnum):
    CREATED = "CREATED"
    PRIVACY_CHECK = "PRIVACY_CHECK"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    QUEUED = "QUEUED"
    STREAMING = "STREAMING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


TRANSITIONS: Final[Mapping[Status, frozenset[Status]]] = {
    Status.CREATED: frozenset({Status.PRIVACY_CHECK}),
    Status.PRIVACY_CHECK: frozenset({Status.AWAITING_APPROVAL, Status.QUEUED, Status.FAILED}),
    Status.AWAITING_APPROVAL: frozenset({Status.QUEUED, Status.CANCELLED, Status.FAILED}),
    Status.QUEUED: frozenset({Status.STREAMING}),
    Status.STREAMING: frozenset(
        {Status.COMPLETED, Status.CANCELLED, Status.PARTIAL, Status.FAILED}
    ),
    Status.COMPLETED: frozenset(),
    Status.PARTIAL: frozenset(),
    Status.CANCELLED: frozenset(),
    Status.FAILED: frozenset(),
}
TERMINAL: Final = frozenset(status for status, targets in TRANSITIONS.items() if not targets)
#: The way of a message that needs no approval.
_FORWARD: Final = {
    Status.CREATED: Status.PRIVACY_CHECK,
    Status.PRIVACY_CHECK: Status.QUEUED,
    Status.QUEUED: Status.STREAMING,
}


class IllegalTransitionError(Exception):
    """The state machine has no such transition."""


class TransitionConflictError(Exception):
    """The message is not in the expected state any more (zero rows updated)."""


class StatusStore(Protocol):
    async def compare_and_set(
        self, message_id: uuid.UUID, old: Status, new: Status, values: Mapping[str, object]
    ) -> bool:
        """UPDATE ... WHERE status = old; False when no row matched."""
        ...


async def transition(
    store: StatusStore,
    message_id: uuid.UUID,
    old: Status,
    new: Status,
    values: Mapping[str, object] | None = None,
) -> None:
    if new not in TRANSITIONS[old]:
        msg = f"{old} -> {new}"
        raise IllegalTransitionError(msg)
    if not await store.compare_and_set(message_id, old, new, values or {}):
        raise TransitionConflictError


async def advance(store: StatusStore, message_id: uuid.UUID, status: Status) -> None:
    """Move a message step by step to STREAMING."""
    while status is not Status.STREAMING:
        if status not in _FORWARD:
            raise IllegalTransitionError(status)
        following = _FORWARD[status]
        await transition(store, message_id, status, following)
        status = following
