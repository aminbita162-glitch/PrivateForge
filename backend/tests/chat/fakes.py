"""In-memory ChatStore: the protocol twin of app.db.chatstore.SqlChatStore."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Any

from app.core.crypto.columns import Sealed
from app.services.chat.states import Status
from app.services.chat.store import (
    ConversationRecord,
    Exchange,
    IdempotencyRecord,
    MessageRecord,
    ProjectDefaults,
    Release,
    SealedText,
)


class MemoryChatStore:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, ConversationRecord] = {}
        self.deleted: set[uuid.UUID] = set()
        self.message_rows: dict[uuid.UUID, MessageRecord] = {}
        self.chunk_rows: dict[tuple[uuid.UUID, int], Sealed] = {}
        self.keys: dict[tuple[uuid.UUID, str], IdempotencyRecord] = {}
        self.texts: list[SealedText] = []
        self.locked: set[uuid.UUID] = set()
        #: Defaults by (user, project).
        self.projects: dict[tuple[uuid.UUID, uuid.UUID], ProjectDefaults] = {}
        self.files: dict[uuid.UUID, list[uuid.UUID]] = {}
        self.history: list[tuple[Status, Status]] = []
        #: Raised by insert_chunk or compare_and_set when set.
        self.chunk_error: Exception | None = None
        self.finish_error: Exception | None = None

    async def insert_conversation(self, row: ConversationRecord) -> None:
        self.rows[row.id] = row

    async def conversation(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> ConversationRecord | None:
        await asyncio.sleep(0)
        row = self.rows.get(conversation_id)
        visible = row is not None and row.user_id == user_id and row.id not in self.deleted
        return row if visible else None

    async def sensitivity(self, conversation_id: uuid.UUID) -> str | None:
        await asyncio.sleep(0)
        row = self.rows.get(conversation_id)
        return None if row is None or row.id in self.deleted else row.sensitivity

    async def raise_sensitivity(self, conversation_id: uuid.UUID, old: str, new: str) -> bool:
        await asyncio.sleep(0)
        row = self.rows[conversation_id]
        if row.sensitivity != old:
            return False
        self.rows[conversation_id] = replace(row, sensitivity=new)
        return True

    async def project_defaults(
        self, user_id: uuid.UUID, project_id: uuid.UUID
    ) -> ProjectDefaults | None:
        return self.projects.get((user_id, project_id))

    async def conversations(self, user_id: uuid.UUID) -> list[ConversationRecord]:
        rows = [r for r in self.rows.values() if r.user_id == user_id and r.id not in self.deleted]
        return sorted(rows, key=lambda row: (row.updated_at, row.id), reverse=True)

    async def update_conversation(
        self, conversation_id: uuid.UUID, values: Mapping[str, object]
    ) -> None:
        changes: dict[str, Any] = dict(values)
        if changes.pop("deleted_at", None) is not None:
            self.deleted.add(conversation_id)
        self.rows[conversation_id] = replace(self.rows[conversation_id], **changes)

    async def messages(self, conversation_id: uuid.UUID) -> list[MessageRecord]:
        await asyncio.sleep(0)
        return [m for m in self.message_rows.values() if m.conversation_id == conversation_id]

    async def message(self, user_id: uuid.UUID, message_id: uuid.UUID) -> MessageRecord | None:
        row = self.message_rows.get(message_id)
        if row is None or await self.conversation(user_id, row.conversation_id) is None:
            return None
        return self.message_rows[message_id]

    async def attachments(self, conversation_id: uuid.UUID) -> dict[uuid.UUID, list[uuid.UUID]]:
        return {
            owner: sorted(items)
            for owner, items in self.files.items()
            if self.message_rows[owner].conversation_id == conversation_id
        }

    async def purge_conversation(
        self, conversation_id: uuid.UUID, user_id: uuid.UUID | None
    ) -> bool:
        row = self.rows.get(conversation_id)
        if row is None or user_id not in (None, row.user_id):
            return False
        del self.rows[conversation_id]
        gone = {m.id for m in self._all() if m.conversation_id == conversation_id}
        for message_id in gone:
            del self.message_rows[message_id]
            self.files.pop(message_id, None)
        self.chunk_rows = {key: v for key, v in self.chunk_rows.items() if key[0] not in gone}
        return True

    async def instructions(self, conversation: ConversationRecord) -> list[SealedText]:
        return self.texts

    async def create_exchange(self, exchange: Exchange) -> None:
        for row in (exchange.question, exchange.answer):
            if row is None:
                continue
            taken = {(m.conversation_id, m.parent_id, m.branch_index) for m in self._all()}
            assert (row.conversation_id, row.parent_id, row.branch_index) not in taken
            assert row.parent_id is None or row.parent_id in self.message_rows
            self.message_rows[row.id] = row
        answer = exchange.answer
        if exchange.question is not None and exchange.attachments:
            self.files[exchange.question.id] = list(exchange.attachments)
        await self.update_conversation(
            answer.conversation_id,
            {"active_leaf_id": answer.id, "updated_at": answer.created_at},
        )
        self.keys[exchange.idempotency.user_id, exchange.idempotency.key] = exchange.idempotency

    def _all(self) -> list[MessageRecord]:
        return list(self.message_rows.values())

    async def compare_and_set(
        self, message_id: uuid.UUID, old: Status, new: Status, values: Mapping[str, object]
    ) -> bool:
        await asyncio.sleep(0)
        if self.finish_error is not None and "completed_at" in values:
            raise self.finish_error
        row = self.message_rows[message_id]
        if row.status != old:
            return False
        changes: dict[str, Any] = dict(values)
        self.message_rows[message_id] = replace(row, status=new.value, **changes)
        self.history.append((old, new))
        return True

    async def insert_chunk(self, message_id: uuid.UUID, seq: int, delta: Sealed) -> None:
        await asyncio.sleep(0)
        if self.chunk_error is not None:
            raise self.chunk_error
        assert (message_id, seq) not in self.chunk_rows
        self.chunk_rows[message_id, seq] = delta

    async def chunks(self, message_id: uuid.UUID) -> list[tuple[int, Sealed]]:
        rows = [(seq, v) for (owner, seq), v in self.chunk_rows.items() if owner == message_id]
        return sorted(rows, key=lambda item: item[0])

    async def idempotency(
        self, user_id: uuid.UUID, key: str, now: datetime
    ) -> IdempotencyRecord | None:
        await asyncio.sleep(0)
        row = self.keys.get((user_id, key))
        return row if row is not None and row.expires_at > now else None

    async def lock_conversation(self, conversation_id: uuid.UUID) -> Release | None:
        await asyncio.sleep(0)
        if conversation_id in self.locked:
            return None
        self.locked.add(conversation_id)

        async def release() -> None:
            self.locked.remove(conversation_id)

        return release
