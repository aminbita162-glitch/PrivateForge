"""Everything a user has, as an encrypted stream (Phase 16 D4)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from app.core.clock import Clock
from app.core.crypto.aead import CryptoError
from app.core.crypto.columns import EncryptedText, Sealed
from app.core.crypto.registry import KeyService
from app.services.audit import Action, AuditEvent, AuditSink
from app.services.chat.store import ChatStore, ConversationRecord
from app.services.chat.vault import Vault as TextVault
from app.services.export import archive
from app.services.export.age import Cipher
from app.services.export.archive import (
    ConversationDoc,
    DocumentDoc,
    EndDoc,
    FileDoc,
    ManifestDoc,
    MemoryDoc,
    MessageDoc,
    ProjectDoc,
)
from app.services.export.store import ExportStore
from app.services.files.store import FileRecord
from app.services.files.vault import Vault, VaultError
from app.services.projects.store import ProjectStore
from app.services.rag.store import MemoryStore


@dataclass(frozen=True)
class ExportParts:
    """Shared by export and import."""

    store: ExportStore
    chat: ChatStore
    projects: ProjectStore
    memory: MemoryStore
    keys: KeyService
    vault: Vault
    audit: AuditSink
    clock: Clock

    def open(self, table: str, column: str, row_id: uuid.UUID, sealed: Sealed) -> str:
        return EncryptedText.open(
            self.keys, table=table, column=column, row_id=row_id, sealed=sealed
        )


@dataclass
class _Totals:
    counts: dict[str, int] = field(default_factory=dict)
    missing: list[uuid.UUID] = field(default_factory=list)

    def add(self, name: str, number: int = 1) -> None:
        self.counts[name] = self.counts.get(name, 0) + number


@dataclass(frozen=True)
class Exporter:
    parts: ExportParts
    cipher: Cipher

    async def encrypted(
        self, user_id: uuid.UUID, recipient: str, actor: uuid.UUID | None
    ) -> AsyncIterator[bytes]:
        event = AuditEvent(Action.CONTENT_EXPORTED, actor=actor, target=str(user_id))
        await self.parts.audit.append(event)
        async for chunk in self.cipher.encrypt(recipient, self.plain(user_id)):
            yield chunk

    async def plain(self, user_id: uuid.UUID) -> AsyncIterator[bytes]:
        """The archive before its encryption; only the cipher may see it."""
        parts, totals = self.parts, _Totals()
        files = {row.id: row for row in await parts.store.files(user_id)}
        yield archive.document(archive.MANIFEST, ManifestDoc(created_at=parts.clock.now()))
        projects = await self._projects(user_id)
        yield archive.lists(archive.PROJECTS, projects)
        totals.add("projects", len(projects))
        memory = await self._memory(user_id)
        yield archive.lists(archive.MEMORY, memory)
        totals.add("memory", len(memory))
        documents = await self._documents(user_id, files)
        yield archive.lists(archive.DOCUMENTS, documents)
        totals.add("documents", len(documents))
        for document in documents:
            async for chunk in self._bytes(files[document.file.id], totals):
                yield chunk
        for row in await parts.chat.conversations(user_id):
            own = [item for item in files.values() if item.conversation_id == row.id]
            doc = await self._conversation(row, own)
            yield archive.conversation(doc)
            totals.add("conversations")
            totals.add("messages", len(doc.messages))
            for item in own:
                async for chunk in self._bytes(item, totals):
                    yield chunk
        end = EndDoc.model_validate({**totals.counts, "missing": totals.missing})
        yield archive.document(archive.END, end)
        yield archive.trailer()

    async def _bytes(self, row: FileRecord, totals: _Totals) -> AsyncIterator[bytes]:
        """One lost file must not stop the export of everything else."""
        try:
            content = await asyncio.to_thread(self.parts.vault.read_bytes, row.id, row.object_key)
        except (VaultError, CryptoError, OSError):
            totals.missing.append(row.id)
            return
        totals.add("files")
        yield archive.file(row.id, content)

    # -- documents of the archive ------------------------------------------------

    async def _projects(self, user_id: uuid.UUID) -> list[ProjectDoc]:
        opened = self.parts.open
        return [
            ProjectDoc.model_validate(
                {
                    "id": row.id,
                    "name": opened("projects", "name_enc", row.id, row.name_enc),
                    "instructions": None
                    if row.instructions_enc is None
                    else opened("projects", "instructions_enc", row.id, row.instructions_enc),
                    "default_sensitivity": row.default_sensitivity,
                    "created_at": row.created_at,
                }
            )
            for row in await self.parts.projects.projects(user_id)
        ]

    async def _memory(self, user_id: uuid.UUID) -> list[MemoryDoc]:
        return [
            MemoryDoc(
                id=row.id,
                content=self.parts.open("memory_items", "content_enc", row.id, row.content_enc),
                enabled=row.enabled,
                created_at=row.created_at,
            )
            for row in await self.parts.memory.memory_items(user_id)
        ]

    def _file(self, row: FileRecord) -> FileDoc:
        sealed = row.original_name_enc
        name = (
            "" if sealed is None else self.parts.open("files", "original_name_enc", row.id, sealed)
        )
        return FileDoc(id=row.id, name=name, mime=row.mime, size=row.size, sha256=row.sha256.hex())

    async def _documents(
        self, user_id: uuid.UUID, files: dict[uuid.UUID, FileRecord]
    ) -> list[DocumentDoc]:
        return [
            DocumentDoc(
                id=row.id,
                title=""
                if row.title_enc is None
                else self.parts.open("documents", "title_enc", row.id, row.title_enc),
                project_id=row.project_id,
                file=self._file(files[row.file_id]),
            )
            for row in await self.parts.projects.library(user_id)
            if row.file_id in files
        ]

    async def _conversation(
        self, row: ConversationRecord, files: list[FileRecord]
    ) -> ConversationDoc:
        texts = TextVault(self.parts.keys)
        await texts.dek(row.id)
        known = {item.id for item in files}
        attached = await self.parts.chat.attachments(row.id)
        messages = [
            MessageDoc.model_validate(
                {
                    **{
                        name: getattr(message, name)
                        for name in MessageDoc.model_fields
                        if name not in {"content", "attachments"}
                    },
                    "content": texts.content(message),
                    "attachments": [item for item in attached.get(message.id, []) if item in known],
                }
            )
            for message in await self.parts.chat.messages(row.id)
        ]
        shared = ("id", "sensitivity", "project_id", "pinned", "archived", "active_leaf_id")
        return ConversationDoc.model_validate(
            {
                **{name: getattr(row, name) for name in (*shared, "created_at", "updated_at")},
                "title": texts.title(row),
                "messages": messages,
                "files": [self._file(item) for item in files],
            }
        )
