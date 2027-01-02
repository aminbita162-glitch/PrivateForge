"""Storage in the memory of this process: the twins of the SQL stores (Phase 13 D7).

A temporary chat uses them in place of the database, and the worker uses them for the files of
such a chat. Content is sealed here as well, with keys that nobody can load again: when the
key service is locked, what is left in memory cannot be read.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, Final

from app.core.crypto.columns import Sealed
from app.core.crypto.registry import ConversationKeyRow, KeyService, RegistryRow
from app.services.chat.states import TERMINAL, Status
from app.services.chat.store import (
    ConversationRecord,
    Exchange,
    IdempotencyRecord,
    MessageRecord,
    ProjectDefaults,
    RecoveryPoint,
    Release,
    SealedText,
)
from app.services.files.store import SCAN_CLEAN, ChunkRecord, DocumentRecord, FileRecord
from app.services.privacy.approvals import Approval, ApprovalState, Binding
from app.services.privacy.pseudonyms import PseudonymRow

_KEK_BYTES: Final = 32


class RamKeyStore:
    """KeyStore for one unlock; there is nothing to rotate."""

    def __init__(self) -> None:
        self._registry: list[RegistryRow] = []
        self._conversations: list[ConversationKeyRow] = []
        self._last = 0

    async def registry_rows(self) -> list[RegistryRow]:
        return list(self._registry)

    async def next_dek_id(self) -> int:
        self._last += 1
        return self._last

    async def insert_registry(
        self, rows: Sequence[RegistryRow], *, retire_kinds: Sequence[str], active_kek_id: int | None
    ) -> None:
        self._registry += rows

    async def set_enc_counts(self, counts: Mapping[int, int]) -> None:
        """The counters live as long as the keys."""

    async def conversation_keys(self, conversation_id: uuid.UUID) -> list[ConversationKeyRow]:
        return [row for row in self._conversations if row.conversation_id == conversation_id]

    async def all_conversation_keys(self) -> list[ConversationKeyRow]:
        return list(self._conversations)

    async def insert_conversation_key(self, row: ConversationKeyRow) -> None:
        self._conversations.append(row)

    async def apply_kek_rotation(
        self,
        *,
        old_kek_id: int,
        new_kek_id: int,
        new_check: bytes,
        registry_wrapped: Mapping[int, bytes],
        conversation_wrapped: Mapping[int, bytes],
    ) -> None:
        raise NotImplementedError


async def throwaway_keys() -> KeyService:
    """An unlocked key service whose keys exist nowhere else."""
    keys = KeyService(RamKeyStore())
    kek = secrets.token_bytes(_KEK_BYTES)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    return keys


class RamChatStore:
    """ChatStore of one or more conversations."""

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

    async def insert_conversation(self, row: ConversationRecord) -> None:
        self.rows[row.id] = row

    async def conversation(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> ConversationRecord | None:
        row = self.rows.get(conversation_id)
        visible = row is not None and row.user_id == user_id and row.id not in self.deleted
        return row if visible else None

    async def sensitivity(self, conversation_id: uuid.UUID) -> str | None:
        row = self.rows.get(conversation_id)
        return None if row is None or row.id in self.deleted else row.sensitivity

    async def raise_sensitivity(self, conversation_id: uuid.UUID, old: str, new: str) -> bool:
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
        return [m for m in self.message_rows.values() if m.conversation_id == conversation_id]

    async def message(self, user_id: uuid.UUID, message_id: uuid.UUID) -> MessageRecord | None:
        row = self.message_rows.get(message_id)
        if row is None or await self.conversation(user_id, row.conversation_id) is None:
            return None
        return self.message_rows[message_id]

    async def recent_recovery_points(self, user_id: uuid.UUID, limit: int) -> list[RecoveryPoint]:
        points = []
        for message in self.message_rows.values():
            if await self.conversation(user_id, message.conversation_id) is not None:
                point = RecoveryPoint.from_message(message)
                if point is not None:
                    points.append(point)
        points.sort(key=lambda point: (point.completed_at, point.id), reverse=True)
        return points[:limit]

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

    async def insert_first_message(self, message: MessageRecord) -> None:
        self.message_rows[message.id] = message
        await self.update_conversation(
            message.conversation_id,
            {"active_leaf_id": message.id, "updated_at": message.created_at},
        )

    async def create_exchange(self, exchange: Exchange) -> None:
        for row in (exchange.question, exchange.answer):
            if row is None:
                continue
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
        row = self.message_rows[message_id]
        if row.status != old:
            return False
        changes: dict[str, Any] = dict(values)
        self.message_rows[message_id] = replace(row, status=new.value, **changes)
        return True

    async def unfinished(self, before: datetime) -> list[MessageRecord]:
        return [m for m in self._all() if m.state not in TERMINAL and m.created_at < before]

    async def insert_chunk(self, message_id: uuid.UUID, seq: int, delta: Sealed) -> None:
        self.chunk_rows[message_id, seq] = delta

    async def chunks(self, message_id: uuid.UUID) -> list[tuple[int, Sealed]]:
        rows = [(seq, v) for (owner, seq), v in self.chunk_rows.items() if owner == message_id]
        return sorted(rows, key=lambda item: item[0])

    async def idempotency(
        self, user_id: uuid.UUID, key: str, now: datetime
    ) -> IdempotencyRecord | None:
        row = self.keys.get((user_id, key))
        return row if row is not None and row.expires_at > now else None

    async def lock_conversation(self, conversation_id: uuid.UUID) -> Release | None:
        if conversation_id in self.locked:
            return None
        self.locked.add(conversation_id)

        async def release() -> None:
            self.locked.remove(conversation_id)

        return release


class RamFileStore:
    """FileStore protocol over a dict; compare-and-set semantics included."""

    def __init__(self, chat: RamChatStore | None = None) -> None:
        self.rows: dict[uuid.UUID, FileRecord] = {}
        self.queued_keys: set[str] = set()
        self._chat = chat or RamChatStore()

    async def insert_file(self, row: FileRecord) -> None:
        self.rows[row.id] = row

    async def insert_archive(self, row: FileRecord) -> FileRecord:
        for existing in self.rows.values():
            if (existing.archive_project_id, existing.archive_source_id) == (
                row.archive_project_id,
                row.archive_source_id,
            ):
                return existing
        await self.insert_file(row)
        return row

    async def project_archive(self, user_id: uuid.UUID, project_id: uuid.UUID) -> list[FileRecord]:
        return [
            row
            for row in self.rows.values()
            if row.user_id == user_id and row.archive_project_id == project_id
        ]

    async def conversation_files(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> list[FileRecord]:
        return [
            row
            for row in self.rows.values()
            if row.user_id == user_id
            and row.conversation_id == conversation_id
            and row.derived_from is None
        ]

    async def stored_bytes(self, user_id: uuid.UUID) -> int:
        return sum(
            row.size
            for row in self.rows.values()
            if row.user_id == user_id and row.scan_status == SCAN_CLEAN
        )

    async def file(self, file_id: uuid.UUID) -> FileRecord | None:
        return self.rows.get(file_id)

    async def owns_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> bool:
        return await self._chat.conversation(user_id, conversation_id) is not None

    async def file_of_user(self, user_id: uuid.UUID, file_id: uuid.UUID) -> FileRecord | None:
        row = self.rows.get(file_id)
        return row if row is not None and row.user_id == user_id else None

    async def files_of_user(self, user_id: uuid.UUID, limit: int) -> list[FileRecord]:
        rows = [
            row
            for row in self.rows.values()
            if row.user_id == user_id
            and row.derived_from is None
            and row.archive_project_id is None
        ]
        return sorted(rows, key=lambda row: (row.created_at, row.id), reverse=True)[:limit]

    async def derived_files(self, file_id: uuid.UUID) -> list[FileRecord]:
        return [row for row in self.rows.values() if row.derived_from == file_id]

    async def set_scan(
        self, file_id: uuid.UUID, old: str, new: str, *, engine: str | None = None
    ) -> bool:
        row = self.rows.get(file_id)
        if row is None or row.scan_status != old:
            return False
        self.rows[file_id] = replace(row, scan_status=new, scan_engine=engine or row.scan_engine)
        return True

    async def set_parse(self, file_id: uuid.UUID, old: str, new: str) -> bool:
        row = self.rows.get(file_id)
        if row is None or row.parse_status != old:
            return False
        self.rows[file_id] = replace(row, parse_status=new)
        return True

    async def set_ocr_text(self, file_id: uuid.UUID, sealed: Sealed) -> bool:
        row = self.rows.get(file_id)
        if row is None:
            return False
        self.rows[file_id] = replace(row, ocr_text_enc=sealed)
        return True

    async def promote_object_key(self, file_id: uuid.UUID, old_key: str, new_key: str) -> bool:
        row = self.rows.get(file_id)
        if row is None or row.object_key != old_key or row.scan_status != "PENDING":
            return False
        self.rows[file_id] = replace(row, object_key=new_key, scan_status="CLEAN")
        return True

    async def delete_file(self, file_id: uuid.UUID) -> bool:
        row = self.rows.pop(file_id, None)
        if row is not None:
            self.queued_keys.add(row.object_key)
        return row is not None

    async def object_keys(self) -> list[str]:
        return [row.object_key for row in self.rows.values()]

    async def purge_queue(self, limit: int) -> list[str]:
        return sorted(self.queued_keys)[:limit]

    async def purged(self, object_keys: list[str]) -> None:
        self.queued_keys.difference_update(object_keys)

    async def pending_files(self, older_than: datetime) -> list[FileRecord]:
        return [
            row
            for row in self.rows.values()
            if "PENDING" in (row.scan_status, row.parse_status) and row.created_at < older_than
        ]

    async def attached(self, file_id: uuid.UUID) -> bool:
        return any(file_id in ids for ids in self._chat.files.values())


class RamDocumentStore:
    """DocumentStore protocol over lists; status moves by compare-and-set."""

    def __init__(self) -> None:
        self.documents: dict[uuid.UUID, DocumentRecord] = {}
        self.chunks: list[ChunkRecord] = []

    async def document_of_file(self, file_id: uuid.UUID) -> DocumentRecord | None:
        return next((row for row in self.documents.values() if row.file_id == file_id), None)

    async def insert_document(self, row: DocumentRecord) -> None:
        self.documents[row.id] = row

    async def add_chunks(
        self, document_id: uuid.UUID, rows: Sequence[ChunkRecord], old: str, new: str
    ) -> bool:
        document = self.documents[document_id]
        if document.status != old:
            return False
        self.documents[document_id] = replace(document, status=new)
        self.chunks += rows
        return True

    async def chunk_count(self, document_id: uuid.UUID) -> int:
        return sum(chunk.document_id == document_id for chunk in self.chunks)

    async def chunks_of_file(self, file_id: uuid.UUID, limit: int) -> list[ChunkRecord]:
        document = await self.document_of_file(file_id)
        rows = [row for row in self.chunks if document and row.document_id == document.id]
        return sorted(rows, key=lambda row: row.idx)[:limit]


class RamPseudonyms:
    """PseudonymStore over a dict."""

    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, str], PseudonymRow] = {}

    async def pseudonyms(self, conversation_id: uuid.UUID) -> list[PseudonymRow]:
        return [row for (owner, _), row in self.rows.items() if owner == conversation_id]

    async def add_pseudonyms(
        self, conversation_id: uuid.UUID, rows: Sequence[PseudonymRow]
    ) -> bool:
        keys = [(conversation_id, row.placeholder) for row in rows]
        if any(key in self.rows for key in keys):
            return False
        self.rows.update(zip(keys, rows, strict=True))
        return True


class RamApprovals:
    """ApprovalStore over a dict."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Approval] = {}

    async def insert(self, approval: Approval) -> None:
        self.rows[approval.id] = approval

    async def get(self, approval_id: uuid.UUID) -> Approval | None:
        return self.rows.get(approval_id)

    async def of_message(self, message_id: uuid.UUID) -> list[Approval]:
        return [row for row in self.rows.values() if row.binding.message_id == message_id]

    async def decide(self, approval_id: uuid.UUID, state: ApprovalState, now: datetime) -> bool:
        row = self.rows[approval_id]
        if row.state is not ApprovalState.PENDING or row.expires_at <= now:
            return False
        self.rows[approval_id] = replace(row, state=state, decided_at=now)
        return True

    async def consume(self, bindings: Sequence[Binding], now: datetime) -> bool:
        rows = dict(self.rows)
        for binding in bindings:
            usable = [
                row
                for row in rows.values()
                if row.binding == binding
                and row.state is ApprovalState.APPROVED
                and row.expires_at > now
            ]
            if not usable:
                return False
            rows[usable[0].id] = replace(usable[0], state=ApprovalState.CONSUMED)
        self.rows = rows
        return True
