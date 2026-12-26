"""An installation in memory with content, and a cipher that does not encrypt."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from typing import IO

from app.core.clock import FrozenClock
from app.core.crypto.columns import ColumnRef, EncryptedText
from app.core.crypto.registry import KeyService
from app.services.chat.store import ConversationRecord, MessageRecord
from app.services.chat.vault import Vault as TextVault
from app.services.export.age import AgeError
from app.services.export.importer import Importer
from app.services.export.service import Exporter, ExportParts
from app.services.export.store import Table
from app.services.files.jobs import JobSender
from app.services.files.service import FileParts, FileService
from app.services.files.store import DocumentRecord, FileRecord
from app.services.files.vault import Vault
from app.services.projects.store import ProjectRecord
from app.services.rag.store import MemoryRecord
from tests.chat.fakes import MemoryChatStore
from tests.core.crypto.fakes import MemoryKeyStore
from tests.files.fakes import MemoryDocumentStore, MemoryFileStore, MemoryJobQueue
from tests.operations.fakes import MemoryOperationStore
from tests.projects.fakes import MemoryProjectStore
from tests.rag.fakes import MemoryRagStore

IDENTITY = b"synthetic identity"
type Owned = ConversationRecord | ProjectRecord | MemoryRecord | DocumentRecord | FileRecord


class PlainCipher:
    """The archive as it is; the right key is IDENTITY."""

    async def encrypt(self, recipient: str, chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        assert recipient.startswith("age1")
        async for chunk in chunks:
            yield chunk

    @contextmanager
    def decrypt(self, archive: Path, identity: bytes) -> Iterator[IO[bytes]]:
        if identity != IDENTITY:
            raise AgeError("wrong key or damaged file")
        yield BytesIO(archive.read_bytes())


class Files(MemoryFileStore):
    """Asks the chat store, like the database does."""

    def __init__(self, chat: MemoryChatStore) -> None:
        super().__init__()
        self.chat = chat

    async def owns_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> bool:
        return await self.chat.conversation(user_id, conversation_id) is not None


class MemoryExportStore:
    def __init__(self, desk: Desk) -> None:
        self._desk = desk

    async def files(self, user_id: uuid.UUID) -> list[FileRecord]:
        rows = self._desk.files.rows.values()
        return [
            row
            for row in rows
            if (row.user_id, row.scan_status, row.derived_from) == (user_id, "CLEAN", None)
        ]

    async def owner_of(self, table: Table, row_id: uuid.UUID) -> uuid.UUID | None:
        desk = self._desk
        tables: dict[Table, Mapping[uuid.UUID, Owned]] = {
            "memory_items": desk.rag.items,
            "conversations": desk.chat.rows,
            "projects": desk.projects.rows,
            "documents": desk.documents.documents,
            "files": desk.files.rows,
        }
        row = tables[table].get(row_id)
        return None if row is None else row.user_id

    async def is_deleted(self, conversation_id: uuid.UUID) -> bool:
        chat = self._desk.chat
        return conversation_id in chat.deleted and conversation_id in chat.rows

    async def add_messages(
        self, conversation: ConversationRecord, rows: Sequence[MessageRecord]
    ) -> None:
        chat = self._desk.chat
        for row in rows:
            assert row.parent_id is None or row.parent_id in chat.message_rows
            chat.message_rows[row.id] = row
        chat.rows[conversation.id] = conversation

    async def attach(self, file_id: uuid.UUID, message_ids: Sequence[uuid.UUID]) -> None:
        for message_id in message_ids:
            links = self._desk.chat.files.setdefault(message_id, [])
            if file_id not in links:
                links.append(file_id)


class Desk:
    def __init__(self, keys: KeyService, clock: FrozenClock, root: Path) -> None:
        self.keys, self.clock = keys, clock
        self.user = uuid.uuid4()
        self.chat = MemoryChatStore()
        self.files, self.documents = Files(self.chat), MemoryDocumentStore()
        self.projects = MemoryProjectStore(self.chat, self.files, self.documents)
        self.rag, self.queue = MemoryRagStore(self.chat), MemoryJobQueue()
        self.store, self.audit = MemoryExportStore(self), MemoryOperationStore()
        self.vault = Vault(root, keys)
        self.mime = "text/plain"
        parts = ExportParts(
            store=self.store,
            chat=self.chat,
            projects=self.projects,
            memory=self.rag,
            keys=keys,
            vault=self.vault,
            audit=self.audit,
            clock=clock,
        )
        service = FileService(
            FileParts(
                store=self.files,
                queue=self.queue,
                keys=keys,
                vault=self.vault,
                clock=clock,
                new_id=uuid.uuid4,
                detector=lambda _: self.mime,
            )
        )
        cipher = PlainCipher()
        jobs = JobSender(self.queue, keys, clock, uuid.uuid4)
        self.exporter = Exporter(parts, cipher)
        self.importer = Importer(parts, service, self.documents, jobs, cipher)

    async def exported(self) -> bytes:
        stream = self.exporter.encrypted(self.user, "age1synthetic", self.user)
        return b"".join([chunk async for chunk in stream])

    async def add_file(
        self, content: bytes, name: str, conversation: uuid.UUID | None = None
    ) -> uuid.UUID:
        """As after the scan."""
        file_id = uuid.uuid4()
        dek_id = (
            self.keys.active_global()
            if conversation is None
            else await self.keys.conversation_dek(conversation)
        )
        key, digest, size = self.vault.write(file_id, dek_id, [content])
        sealed = await EncryptedText.seal(
            self.keys, ColumnRef("files", "original_name_enc", file_id, dek_id), name
        )
        self.files.rows[file_id] = FileRecord(
            id=file_id,
            user_id=self.user,
            key_scope="user_global" if conversation is None else "conversation",
            conversation_id=conversation,
            object_key=key,
            sha256=digest,
            mime="text/plain",
            size=size,
            original_name_enc=sealed,
            scan_status="CLEAN",
            scan_engine="sandbox-only",
            parse_status="DONE",
            ocr_text_enc=None,
            derived_from=None,
            created_at=self.clock.now(),
        )
        return file_id


@dataclass
class Content:
    """What `fill` made."""

    project: uuid.UUID
    document: uuid.UUID
    library_file: uuid.UUID
    conversation: uuid.UUID
    messages: list[uuid.UUID]
    attachment: uuid.UUID
    memory: uuid.UUID


async def fill(desk: Desk) -> Content:
    """A project with a document, a note, and a conversation with two branches and a file."""
    keys, now = desk.keys, desk.clock.now()
    project, document, memory, conversation = (uuid.uuid4() for _ in range(4))
    name = await EncryptedText.seal(
        keys, ColumnRef("projects", "name_enc", project, keys.active_global()), "Garden"
    )
    await desk.projects.insert_project(ProjectRecord(project, desk.user, name, now))
    note = await EncryptedText.seal(
        keys, ColumnRef("memory_items", "content_enc", memory, keys.active_global()), "likes tea"
    )
    await desk.rag.insert_memory(MemoryRecord(memory, desk.user, note, now, enabled=False))
    library_file = await desk.add_file(b"roses in the garden", "roses.txt")
    title = await EncryptedText.seal(
        keys, ColumnRef("documents", "title_enc", document, keys.active_global()), "Roses"
    )
    await desk.documents.insert_document(
        DocumentRecord(document, desk.user, library_file, title, "DONE")
    )
    await desk.projects.link(project, document)

    texts = TextVault(keys)
    row = ConversationRecord(
        conversation, desk.user, "LOCAL_ONLY", now, now, project_id=project, pinned=True
    )
    await desk.chat.insert_conversation(row)
    dek_id = await texts.dek(conversation)
    ids = [uuid.uuid4() for _ in range(4)]
    plan = [
        (ids[0], None, 0, "user", "What grows here?", "COMPLETED"),
        (ids[1], ids[0], 0, "assistant", "Roses.", "COMPLETED"),
        (ids[2], ids[0], 1, "assistant", "Tulips.", "PARTIAL"),
        (ids[3], ids[2], 0, "user", "Unfinished", "STREAMING"),
    ]
    for index, (message, parent, branch, role, text, status) in enumerate(plan):
        desk.chat.message_rows[message] = MessageRecord(
            id=message,
            conversation_id=conversation,
            parent_id=parent,
            branch_index=branch,
            role=role,
            content_enc=await texts.seal_content(dek_id, message, text),
            key_version=1,
            status=status,
            created_at=now + timedelta(seconds=index),
        )
    attachment = await desk.add_file(b"a plan of the garden", "plan.txt", conversation)
    desk.chat.files[ids[0]] = [attachment]
    desk.chat.rows[conversation] = replace(
        row,
        title_enc=await texts.seal_title(dek_id, conversation, "The garden"),
        active_leaf_id=ids[1],
    )
    return Content(project, document, library_file, conversation, ids, attachment, memory)


async def new_desk(clock: FrozenClock, root: Path) -> Desk:
    keys = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    root.mkdir()
    vault = Vault(root, keys)
    vault.prepare()
    return Desk(keys, clock, root)
