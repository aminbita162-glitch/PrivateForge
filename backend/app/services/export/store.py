"""What export and import need beyond the stores of the other services."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Literal, Protocol

from app.services.chat.store import ConversationRecord, MessageRecord
from app.services.files.store import FileRecord

type Table = Literal["conversations", "projects", "memory_items", "documents", "files"]


class ExportStore(Protocol):
    async def files(self, user_id: uuid.UUID) -> list[FileRecord]:
        """Clean originals; what the pipeline derived from them is made again."""
        ...

    async def owner_of(self, table: Table, row_id: uuid.UUID) -> uuid.UUID | None:
        """Whose row this is, also when it is only marked as deleted."""
        ...

    async def is_deleted(self, conversation_id: uuid.UUID) -> bool: ...

    async def add_messages(
        self,
        conversation: ConversationRecord,
        rows: Sequence[MessageRecord],
    ) -> None:
        """Parents first, in one transaction with title and active message of the conversation."""
        ...

    async def attach(self, file_id: uuid.UUID, message_ids: Sequence[uuid.UUID]) -> None:
        """Links that exist stay as they are."""
        ...
