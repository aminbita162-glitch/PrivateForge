"""Restore from an export (Phase 16 D4): `pfctl import`.

Nothing is written before the whole archive was read once. Ids stay the same, what exists already
is left alone and what is missing is added, so an import that was interrupted is repeated. Texts
are encrypted with the keys of this installation; files go through quarantine, scan and parser
like every upload.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

from app.core.crypto.columns import ColumnRef, EncryptedText, Sealed
from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent
from app.services.chat.states import TERMINAL, Status
from app.services.chat.store import ConversationRecord, MessageRecord
from app.services.chat.vault import Vault as TextVault
from app.services.export import archive
from app.services.export.age import Cipher
from app.services.export.archive import (
    ArchiveError,
    ConversationDoc,
    DocumentDoc,
    FileBytes,
    FileDoc,
    Item,
    MemoryDoc,
    MessageDoc,
    ProjectDoc,
)
from app.services.export.service import ExportParts
from app.services.export.store import Table
from app.services.files.jobs import JobSender
from app.services.files.service import Checked, FileService
from app.services.files.store import JOB_EMBED, DocumentRecord, DocumentStore, FileRecord
from app.services.files.validate import REPOSITORY_MIME, check_repository
from app.services.projects.service import FIRST_PAGE
from app.services.projects.store import ProjectRecord
from app.services.rag.store import MemoryRecord


@dataclass
class Report:
    """Counts by kind; an id is no content."""

    added: dict[str, int] = field(default_factory=dict)
    kept: dict[str, int] = field(default_factory=dict)
    #: Files that this version refuses.
    refused: list[uuid.UUID] = field(default_factory=list)
    #: Rows that belong to another user.
    foreign: list[uuid.UUID] = field(default_factory=list)

    def count(self, kind: str, *, new: bool) -> None:
        counts = self.added if new else self.kept
        counts[kind] = counts.get(kind, 0) + 1


@dataclass(frozen=True)
class Importer:
    parts: ExportParts
    files: FileService
    documents: DocumentStore
    jobs: JobSender
    cipher: Cipher

    def _items(self, path: Path, identity: bytes) -> Iterator[Item]:
        with self.cipher.decrypt(path, identity) as stream:
            yield from archive.read(stream)

    def verify(self, path: Path, identity: bytes) -> archive.EndDoc:
        """Read and check everything; raises ArchiveError or AgeError."""
        end = [item for item in self._items(path, identity) if isinstance(item, archive.EndDoc)]
        return end[0]

    async def run(self, user_id: uuid.UUID, path: Path, identity: bytes) -> Report:
        self.verify(path, identity)
        run = _Run(self, user_id)
        for item in self._items(path, identity):
            await run.take(item)
        event = AuditEvent(Action.CONTENT_IMPORTED, target=str(user_id))
        await self.parts.audit.append(event)
        await self.jobs.send(JOB_EMBED, {})
        return run.report


@dataclass
class _Run:
    importer: Importer
    user_id: uuid.UUID
    report: Report = field(default_factory=Report)
    #: What to do with the bytes that follow their description.
    waiting: dict[uuid.UUID, tuple[FileDoc, DocumentDoc | ConversationDoc]] = field(
        default_factory=dict
    )

    @property
    def parts(self) -> ExportParts:
        return self.importer.parts

    async def take(self, item: Item) -> None:
        if isinstance(item, FileBytes):
            await self._file(item)
        elif isinstance(item, ConversationDoc):
            await self._conversation(item)
        elif isinstance(item, list):
            for entry in item:
                await self._entry(entry)

    async def _entry(self, entry: ProjectDoc | MemoryDoc | DocumentDoc) -> None:
        if isinstance(entry, ProjectDoc):
            await self._project(entry)
        elif isinstance(entry, MemoryDoc):
            await self._memory(entry)
        else:
            # The row needs its file, so it is written together with the bytes.
            self.waiting[entry.file.id] = (entry.file, entry)

    async def _new(self, table: Table, row_id: uuid.UUID) -> bool:
        owner = await self.parts.store.owner_of(table, row_id)
        if owner is not None and owner != self.user_id:
            self.report.foreign.append(row_id)
            return False
        self.report.count(table, new=owner is None)
        return owner is None

    async def _seal(self, table: str, column: str, row_id: uuid.UUID, text: str) -> Sealed:
        keys = self.parts.keys
        return await EncryptedText.seal(
            keys, ColumnRef(table, column, row_id, keys.active_global()), text
        )

    async def _project(self, doc: ProjectDoc) -> None:
        if not await self._new("projects", doc.id):
            return
        row = ProjectRecord(
            id=doc.id,
            user_id=self.user_id,
            name_enc=await self._seal("projects", "name_enc", doc.id, doc.name),
            created_at=doc.created_at,
            instructions_enc=None
            if doc.instructions is None
            else await self._seal("projects", "instructions_enc", doc.id, doc.instructions),
            default_sensitivity=doc.default_sensitivity,
        )
        await self.parts.projects.insert_project(row)

    async def _memory(self, doc: MemoryDoc) -> None:
        if await self._new("memory_items", doc.id):
            sealed = await self._seal("memory_items", "content_enc", doc.id, doc.content)
            row = MemoryRecord(doc.id, self.user_id, sealed, doc.created_at, enabled=doc.enabled)
            await self.parts.memory.insert_memory(row)

    async def _own_project(self, project_id: uuid.UUID | None) -> uuid.UUID | None:
        if project_id is None:
            return None
        project = await self.parts.projects.project(self.user_id, project_id)
        return None if project is None else project.id

    # -- conversations -----------------------------------------------------------

    async def _conversation(self, doc: ConversationDoc) -> None:
        parts = self.parts
        # Deleted here, but its rows still wait for the purge. The user is part of the condition.
        if await parts.store.is_deleted(doc.id) and await parts.chat.purge_conversation(
            doc.id, self.user_id
        ):
            parts.keys.forget_conversation(doc.id)
        new = await self._new("conversations", doc.id)
        row = await parts.chat.conversation(self.user_id, doc.id)
        if new:
            row = ConversationRecord(
                id=doc.id,
                user_id=self.user_id,
                sensitivity=doc.sensitivity,
                created_at=doc.created_at,
                updated_at=doc.updated_at,
                project_id=await self._own_project(doc.project_id),
                pinned=doc.pinned,
                archived=doc.archived,
            )
            await parts.chat.insert_conversation(row)
        if row is None:
            return
        for item in doc.files:
            self.waiting[item.id] = (item, doc)
        await self._messages(doc, row)

    async def _messages(self, doc: ConversationDoc, row: ConversationRecord) -> None:
        texts = TextVault(self.parts.keys)
        dek_id = await texts.dek(row.id)
        existing = await self.parts.chat.messages(row.id)
        known = {message.id for message in existing}
        taken = {(message.parent_id, message.branch_index) for message in existing}
        rows: list[MessageRecord] = []
        for message in _parents_first(doc.messages, known):
            branch = message.branch_index
            while (message.parent_id, branch) in taken:
                branch += 1
            taken.add((message.parent_id, branch))
            done = message.status in TERMINAL
            rows.append(
                MessageRecord(
                    id=message.id,
                    conversation_id=row.id,
                    parent_id=message.parent_id,
                    branch_index=branch,
                    role=message.role,
                    content_enc=await texts.seal_content(dek_id, message.id, message.content),
                    key_version=texts.key_version(dek_id),
                    # Nobody works on an answer that was not finished at the export.
                    status=(message.status if done else Status.CANCELLED).value,
                    created_at=message.created_at,
                    error_code=message.error_code,
                    tokens_in=message.tokens_in,
                    tokens_out=message.tokens_out,
                    cost_usd=message.cost_usd,
                    completed_at=message.completed_at if done else message.created_at,
                )
            )
            self.report.count("messages", new=True)
        title = row.title_enc
        if title is None and doc.title is not None:
            title = await texts.seal_title(dek_id, row.id, doc.title)
        leaf = row.active_leaf_id
        if leaf is None and doc.active_leaf_id in known | {item.id for item in rows}:
            leaf = doc.active_leaf_id
        changed = replace(row, title_enc=title, active_leaf_id=leaf)
        await self.parts.store.add_messages(changed, rows)

    # -- files -------------------------------------------------------------------

    async def _file(self, item: FileBytes) -> None:
        found = self.waiting.pop(item.id, None)
        if found is None:
            return
        entry, owner = found
        document = owner if isinstance(owner, DocumentDoc) else None
        conversation = owner if isinstance(owner, ConversationDoc) else None
        if await self._new("files", item.id):
            try:
                check = (
                    check_repository(item.content)
                    if document is not None and entry.mime == REPOSITORY_MIME
                    else self.importer.files.check(item.content)
                )
            except ApiError:
                self.report.refused.append(item.id)
                return
            await self.importer.files.store(
                self.user_id,
                None if conversation is None else conversation.id,
                entry.name,
                Checked(item.content, check, item.id),
                None if document is None else self._stored(document),
            )
        if conversation is not None:
            wanted = [item_.id for item_ in conversation.messages if item.id in item_.attachments]
            await self.parts.store.attach(item.id, wanted)

    def _stored(self, doc: DocumentDoc) -> Callable[[FileRecord], Awaitable[None]]:
        """Writes the document before the pipeline starts to read its file."""

        async def insert(row: FileRecord) -> None:
            if not await self._new("documents", doc.id):
                return
            title = await self._seal("documents", "title_enc", doc.id, doc.title)
            record = DocumentRecord(doc.id, self.user_id, row.id, title, FIRST_PAGE)
            await self.importer.documents.insert_document(record)
            project_id = await self._own_project(doc.project_id)
            if project_id is not None:
                await self.parts.projects.link(project_id, doc.id)

        return insert


def _parents_first(messages: Iterable[MessageDoc], known: set[uuid.UUID]) -> list[MessageDoc]:
    """Messages that are not there yet, in an order that the foreign key allows."""
    waiting = {message.id: message for message in messages if message.id not in known}
    ready = set(known)
    ordered: list[MessageDoc] = []
    while waiting:
        layer = [
            message
            for message in waiting.values()
            if message.parent_id is None or message.parent_id in ready
        ]
        if not layer:
            raise ArchiveError("a message has no parent")
        for message in layer:
            ready.add(message.id)
            ordered.append(waiting.pop(message.id))
    return ordered
