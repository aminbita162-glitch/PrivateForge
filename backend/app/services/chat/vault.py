"""Sealing and opening of conversation content with the conversation's DEK (C3)."""

from __future__ import annotations

import uuid

from app.core.crypto.columns import (
    ColumnRef,
    EncryptedJSON,
    EncryptedText,
    JSONValue,
    Sealed,
    composite_row_id,
)
from app.core.crypto.registry import KeyService
from app.services.chat.store import ConversationRecord, MessageRecord, SealedText


class Vault:
    def __init__(self, keys: KeyService) -> None:
        self._keys = keys

    async def dek(self, conversation_id: uuid.UUID) -> int:
        """Load the keys of a conversation (needed before anything is opened)."""
        return await self._keys.conversation_dek(conversation_id)

    def key_version(self, dek_id: int) -> int:
        return self._keys.key_version_of(dek_id)

    def forget(self, conversation_id: uuid.UUID) -> None:
        self._keys.forget_conversation(conversation_id)

    async def seal_title(self, dek_id: int, conversation_id: uuid.UUID, title: str) -> Sealed:
        ref = ColumnRef("conversations", "title_enc", conversation_id, dek_id)
        return await EncryptedText.seal(self._keys, ref, title)

    async def seal_content(self, dek_id: int, message_id: uuid.UUID, content: str) -> Sealed:
        ref = ColumnRef("messages", "content_enc", message_id, dek_id)
        return await EncryptedText.seal(self._keys, ref, content)

    async def seal_deltas(
        self, dek_id: int, message_id: uuid.UUID, seq: int, deltas: list[str]
    ) -> Sealed:
        """One message_chunks row: the deltas of the events that end with `seq`."""
        row_id = composite_row_id(message_id, seq)
        ref = ColumnRef("message_chunks", "delta_enc", row_id, dek_id)
        value: list[JSONValue] = [*deltas]
        return await EncryptedJSON.seal(self._keys, ref, value)

    async def seal_report(
        self, dek_id: int, message_id: uuid.UUID, seq: int, report: dict[str, JSONValue]
    ) -> Sealed:
        """The privacy.report event as a message_chunks row: an object, not a list of deltas."""
        ref = ColumnRef("message_chunks", "delta_enc", composite_row_id(message_id, seq), dek_id)
        return await EncryptedJSON.seal(self._keys, ref, report)

    def title(self, row: ConversationRecord) -> str | None:
        if row.title_enc is None:
            return None
        return self.text(SealedText("conversations", "title_enc", row.id, row.title_enc))

    def content(self, row: MessageRecord) -> str:
        return self.text(SealedText("messages", "content_enc", row.id, row.content_enc))

    def _chunk(self, message_id: uuid.UUID, seq: int, value: Sealed) -> JSONValue:
        return EncryptedJSON.open(
            self._keys,
            table="message_chunks",
            column="delta_enc",
            row_id=composite_row_id(message_id, seq),
            sealed=value,
        )

    def report(self, message_id: uuid.UUID, seq: int, value: Sealed) -> dict[str, JSONValue] | None:
        """The stored privacy.report; None when the row holds text."""
        opened = self._chunk(message_id, seq, value)
        return opened if isinstance(opened, dict) else None

    def deltas(self, message_id: uuid.UUID, seq: int, value: Sealed) -> list[tuple[int, str]]:
        """(event seq, text) of every delta in a message_chunks row."""
        opened = self._chunk(message_id, seq, value)
        texts = [str(item) for item in opened] if isinstance(opened, list) else []
        first = seq - len(texts) + 1
        return list(enumerate(texts, start=first))

    def text(self, item: SealedText) -> str:
        return EncryptedText.open(
            self._keys, table=item.table, column=item.column, row_id=item.row_id, sealed=item.value
        )
