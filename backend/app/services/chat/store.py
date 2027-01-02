"""Persistence contract of the chat services (C2 chat core). app.db.chatstore implements it."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from app.core.crypto.columns import Sealed
from app.services.chat.states import Status, StatusStore


@dataclass(frozen=True)
class ConversationRecord:
    id: uuid.UUID
    user_id: uuid.UUID
    sensitivity: str
    created_at: datetime
    updated_at: datetime
    project_id: uuid.UUID | None = None
    title_enc: Sealed | None = None
    model_profile_id: uuid.UUID | None = None
    system_prompt_id: uuid.UUID | None = None
    active_leaf_id: uuid.UUID | None = None
    pinned: bool = False
    archived: bool = False


@dataclass(frozen=True)
class ProjectDefaults:
    """What a conversation takes over from its project."""

    sensitivity: str
    profile_id: uuid.UUID | None


@dataclass(frozen=True)
class MessageRecord:
    id: uuid.UUID
    conversation_id: uuid.UUID
    parent_id: uuid.UUID | None
    branch_index: int
    role: str
    content_enc: Sealed
    key_version: int
    status: str
    created_at: datetime
    error_code: str | None = None
    model_profile_id: uuid.UUID | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: Decimal | None = None
    completed_at: datetime | None = None

    @property
    def state(self) -> Status:
        return Status(self.status)


@dataclass(frozen=True)
class RecoveryPoint:
    id: uuid.UUID
    conversation_id: uuid.UUID
    completed_at: datetime

    @classmethod
    def from_message(cls, row: MessageRecord) -> RecoveryPoint | None:
        if row.role != "assistant" or row.state is not Status.COMPLETED or row.completed_at is None:
            return None
        return cls(row.id, row.conversation_id, row.completed_at)


@dataclass(frozen=True)
class IdempotencyRecord:
    user_id: uuid.UUID
    key: str
    request_hash: bytes
    response_message_id: uuid.UUID | None
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class Exchange:
    """Everything a new request writes, in one transaction."""

    #: None when an existing user message gets another answer (regenerate).
    question: MessageRecord | None
    answer: MessageRecord
    idempotency: IdempotencyRecord
    #: Files of the question (attachments).
    attachments: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class SealedText:
    """A ciphertext with the location its AAD needs."""

    table: str
    column: str
    row_id: uuid.UUID
    value: Sealed


Release = Callable[[], Awaitable[None]]


class ChatStore(StatusStore, Protocol):
    async def insert_conversation(self, row: ConversationRecord) -> None: ...

    async def conversation(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> ConversationRecord | None:
        """A conversation of this user that is not deleted."""
        ...

    async def sensitivity(self, conversation_id: uuid.UUID) -> str | None:
        """The stored sensitivity right now (second policy layer); None when deleted."""
        ...

    async def raise_sensitivity(self, conversation_id: uuid.UUID, old: str, new: str) -> bool:
        """Compare-and-set, so parallel changes cannot lower it; False when `old` is stale."""
        ...

    async def project_defaults(
        self, user_id: uuid.UUID, project_id: uuid.UUID
    ) -> ProjectDefaults | None:
        """None when the user has no such project."""
        ...

    async def conversations(self, user_id: uuid.UUID) -> list[ConversationRecord]:
        """Newest activity first."""
        ...

    async def update_conversation(
        self, conversation_id: uuid.UUID, values: Mapping[str, object]
    ) -> None: ...

    async def messages(self, conversation_id: uuid.UUID) -> list[MessageRecord]: ...

    async def message(self, user_id: uuid.UUID, message_id: uuid.UUID) -> MessageRecord | None: ...

    async def recent_recovery_points(
        self, user_id: uuid.UUID, limit: int
    ) -> list[RecoveryPoint]: ...

    async def attachments(self, conversation_id: uuid.UUID) -> dict[uuid.UUID, list[uuid.UUID]]:
        """File ids by message id, for every question with files."""
        ...

    async def purge_conversation(
        self, conversation_id: uuid.UUID, user_id: uuid.UUID | None
    ) -> bool:
        """DELETE with every cascade in one transaction, also when it was marked as deleted.

        `user_id` None = any owner (pfctl); False when there is no such conversation.
        """
        ...

    async def instructions(self, conversation: ConversationRecord) -> list[SealedText]:
        """System prompt and project instructions, in this order."""
        ...

    async def insert_first_message(self, message: MessageRecord) -> None: ...

    async def create_exchange(self, exchange: Exchange) -> None:
        """Insert the rows, move active_leaf_id and record the idempotency key."""
        ...

    async def unfinished(self, before: datetime) -> list[MessageRecord]:
        """Answers older than `before` that are in no final state, also of deleted conversations."""
        ...

    async def insert_chunk(self, message_id: uuid.UUID, seq: int, delta: Sealed) -> None: ...

    async def chunks(self, message_id: uuid.UUID) -> list[tuple[int, Sealed]]: ...

    async def idempotency(
        self, user_id: uuid.UUID, key: str, now: datetime
    ) -> IdempotencyRecord | None:
        """The record of a key that has not expired."""
        ...

    async def lock_conversation(self, conversation_id: uuid.UUID) -> Release | None:
        """Session-level advisory lock on its own connection (DEV-4); None when busy."""
        ...
