"""In-memory ChatStore: RamChatStore with the failures and checks that the tests need."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from datetime import datetime

from app.core.crypto.columns import Sealed
from app.services.chat.states import Status
from app.services.chat.store import (
    ConversationRecord,
    Exchange,
    IdempotencyRecord,
    MessageRecord,
    Release,
)
from app.services.temporary.stores import RamChatStore


class MemoryChatStore(RamChatStore):
    """Every call gives other tasks a turn, like a database does."""

    def __init__(self) -> None:
        super().__init__()
        self.history: list[tuple[Status, Status]] = []
        #: Raised by insert_chunk or compare_and_set when set.
        self.chunk_error: Exception | None = None
        self.finish_error: Exception | None = None

    async def conversation(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> ConversationRecord | None:
        await asyncio.sleep(0)
        return await super().conversation(user_id, conversation_id)

    async def sensitivity(self, conversation_id: uuid.UUID) -> str | None:
        await asyncio.sleep(0)
        return await super().sensitivity(conversation_id)

    async def raise_sensitivity(self, conversation_id: uuid.UUID, old: str, new: str) -> bool:
        await asyncio.sleep(0)
        return await super().raise_sensitivity(conversation_id, old, new)

    async def messages(self, conversation_id: uuid.UUID) -> list[MessageRecord]:
        await asyncio.sleep(0)
        return await super().messages(conversation_id)

    async def create_exchange(self, exchange: Exchange) -> None:
        for row in (exchange.question, exchange.answer):
            if row is None:
                continue
            taken = {(m.conversation_id, m.parent_id, m.branch_index) for m in self._all()}
            assert (row.conversation_id, row.parent_id, row.branch_index) not in taken
            known = {*self.message_rows, *([exchange.question.id] if exchange.question else [])}
            assert row.parent_id is None or row.parent_id in known
        await super().create_exchange(exchange)

    async def compare_and_set(
        self, message_id: uuid.UUID, old: Status, new: Status, values: Mapping[str, object]
    ) -> bool:
        await asyncio.sleep(0)
        if self.finish_error is not None and "completed_at" in values:
            raise self.finish_error
        changed = await super().compare_and_set(message_id, old, new, values)
        if changed:
            self.history.append((old, new))
        return changed

    async def insert_chunk(self, message_id: uuid.UUID, seq: int, delta: Sealed) -> None:
        await asyncio.sleep(0)
        if self.chunk_error is not None:
            raise self.chunk_error
        assert (message_id, seq) not in self.chunk_rows
        await super().insert_chunk(message_id, seq, delta)

    async def idempotency(
        self, user_id: uuid.UUID, key: str, now: datetime
    ) -> IdempotencyRecord | None:
        await asyncio.sleep(0)
        return await super().idempotency(user_id, key, now)

    async def lock_conversation(self, conversation_id: uuid.UUID) -> Release | None:
        await asyncio.sleep(0)
        return await super().lock_conversation(conversation_id)
