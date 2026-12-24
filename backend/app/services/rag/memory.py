"""Memory (C9, Phase 13 D4): short notes that the user writes, and nobody else.

A note with a secret (class S) is refused instead of masked: memory is sent along with later
questions, and a hole in a note would help nobody.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from app.core.clock import Clock
from app.core.crypto.columns import ColumnRef, EncryptedText
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.files.jobs import JobSender
from app.services.files.store import JOB_EMBED
from app.services.privacy.redaction import Redactor
from app.services.rag.index import IndexKeeper
from app.services.rag.store import MemoryRecord, MemoryStore

MAX_ITEMS: Final = 500


@dataclass(frozen=True)
class MemoryView:
    row: MemoryRecord
    content: str = field(repr=False)


@dataclass(frozen=True)
class MemoryService:
    store: MemoryStore
    index: IndexKeeper
    keys: KeyService
    redactor: Redactor
    jobs: JobSender
    clock: Clock
    new_id: Callable[[], uuid.UUID]

    async def items(self, user_id: uuid.UUID) -> list[MemoryView]:
        rows = await self.store.memory_items(user_id)
        return [
            MemoryView(
                row,
                EncryptedText.open(
                    self.keys,
                    table="memory_items",
                    column="content_enc",
                    row_id=row.id,
                    sealed=row.content_enc,
                ),
            )
            for row in rows
        ]

    async def create(self, user_id: uuid.UUID, content: str) -> MemoryView:
        if (await self.redactor.mask_secrets(content)).report.secrets_masked:
            raise ApiError(422, "MEMORY_HAS_SECRET")
        if len(await self.store.memory_items(user_id)) >= MAX_ITEMS:
            raise ApiError(409, "MEMORY_FULL")
        item_id = self.new_id()
        ref = ColumnRef("memory_items", "content_enc", item_id, self.keys.active_global())
        row = MemoryRecord(
            item_id, user_id, await EncryptedText.seal(self.keys, ref, content), self.clock.now()
        )
        await self.store.insert_memory(row)
        await self.jobs.send(JOB_EMBED, {})
        return MemoryView(row, content)

    async def enable(self, user_id: uuid.UUID, item_id: uuid.UUID, enabled: bool) -> None:
        if not await self.store.enable_memory(user_id, item_id, enabled):
            raise ApiError(404, "NOT_FOUND")
        if not enabled:
            await self.index.forget(item_id)

    async def delete(self, user_id: uuid.UUID, item_id: uuid.UUID) -> None:
        """The row goes with its vector, and the words leave the index before the answer."""
        if not await self.store.delete_memory(user_id, item_id):
            raise ApiError(404, "NOT_FOUND")
        await self.index.forget(item_id)
