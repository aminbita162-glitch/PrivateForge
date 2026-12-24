"""Keeps the lexical index equal to the database (C9 D2).

Before every search the revisions of all groups are compared with what is in the index: one
light query, and only what changed is read and decrypted. So a write or a delete of any process
(worker, pfctl) shows up without a message between the processes. Deletes of this process
remove their entries at once and do not wait for that. The index is built after the unlock,
built from nothing once per day, and dropped with the process.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Final

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.crypto.aead import CryptoError
from app.core.crypto.columns import EncryptedText, Sealed
from app.core.crypto.registry import KeyService
from app.core.timing import Sleep
from app.services.rag.lexical import Entry, Hit, IndexFullError, Kind, LexicalIndex, Query
from app.services.rag.store import Group, GroupKind, IndexSource

REBUILD_S: Final = 24 * 3600.0
#: Pause between two looks of the background task (keys not there yet, new rows).
LOOK_S: Final = 30.0
#: Rows decrypted before other tasks get their turn.
BATCH: Final = 200

log = structlog.get_logger("app.rag")


class IndexKeeper:
    def __init__(self, source: IndexSource, keys: KeyService, max_bytes: int) -> None:
        self._source = source
        self._keys = keys
        self._lexical = LexicalIndex(max_bytes)
        self._known: dict[uuid.UUID, str] = {}
        self._lock = asyncio.Lock()
        #: The index was full: it holds titles and memory only (C9 fallback).
        self.titles_only = False
        self.built = False

    def __len__(self) -> int:
        return len(self._lexical)

    @property
    def size_bytes(self) -> int:
        return self._lexical.size_bytes

    async def search(self, query: Query) -> list[Hit]:
        """Entries for a query, on the state of the database at this moment."""
        await self.refresh()
        return await asyncio.to_thread(self._lexical.search, query)

    async def forget(self, group: uuid.UUID) -> None:
        """Remove a deleted conversation, document or memory item at once."""
        async with self._lock:
            self._known.pop(group, None)
            await asyncio.to_thread(self._lexical.remove_group, group)

    async def refresh(self) -> None:
        async with self._lock:
            current = {group.id: group for group in await self._source.groups()}
            for gone in self._known.keys() - current.keys():
                await asyncio.to_thread(self._lexical.remove_group, gone)
                del self._known[gone]
            for group in current.values():
                if self._known.get(group.id) == group.revision:
                    continue
                try:
                    await self._read(group)
                except IndexFullError:
                    if self.titles_only:
                        raise
                    log.warning("rag.index_full", groups=len(self._known))
                    self.titles_only = True
                    await asyncio.to_thread(self._lexical.clear)
                    self._known.clear()
                    break
            else:
                self.built = True
                return
        await self.refresh()

    async def rebuild(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._lexical.clear)
            self._known.clear()
            self.titles_only = False
        await self.refresh()

    async def run(self, unlocked: Callable[[], bool], sleep: Sleep) -> None:
        """Build after the unlock, then keep up; from nothing once per day."""
        waited = 0.0
        while True:
            if unlocked():
                try:
                    if waited >= REBUILD_S:
                        waited = 0.0
                        await self.rebuild()
                    else:
                        await self.refresh()
                except (SQLAlchemyError, OSError, CryptoError, IndexFullError) as exc:
                    log.warning("rag.index_failed", error_type=type(exc).__name__)
            await sleep(LOOK_S)
            waited += LOOK_S

    # -- reading ---------------------------------------------------------------

    async def _read(self, group: Group) -> None:
        await asyncio.to_thread(self._lexical.remove_group, group.id)
        if group.kind is GroupKind.CONVERSATION:
            await self._conversation(group)
        elif group.kind is GroupKind.DOCUMENT:
            await self._document(group)
        else:
            for item in await self._source.memory_texts([group.id]):
                text = self._open("memory_items", "content_enc", item.id, item.text_enc)
                await self._add([self._entry(group, Kind.MEMORY, item.id, text)])
        self._known[group.id] = group.revision

    async def _conversation(self, group: Group) -> None:
        if await self._keys.load_conversation(group.id) is None:
            return
        texts = await self._source.conversation_texts(group.id)
        if texts.title_enc is not None:
            title = self._open("conversations", "title_enc", group.id, texts.title_enc)
            await self._add([self._entry(group, Kind.TITLE, group.id, title)])
        rows = [] if self.titles_only else texts.messages
        for at in range(0, len(rows), BATCH):
            await self._add(
                [
                    self._entry(
                        group, Kind.MESSAGE, key, self._open("messages", "content_enc", key, value)
                    )
                    for key, value in rows[at : at + BATCH]
                ]
            )

    async def _document(self, group: Group) -> None:
        scope = group.conversation_id
        if self.titles_only:
            return
        if scope is not None and await self._keys.load_conversation(scope) is None:
            return
        at = 0
        while rows := await self._source.document_texts(group.id, at, BATCH):
            await self._add(
                [
                    self._entry(
                        group,
                        Kind.CHUNK,
                        row.id,
                        self._open("doc_chunks", "text_enc", row.id, row.text_enc),
                    )
                    for row in rows
                ]
            )
            at += len(rows)

    async def _add(self, entries: list[Entry]) -> None:
        await asyncio.to_thread(self._lexical.add, [entry for entry in entries if entry.text])

    @staticmethod
    def _entry(group: Group, kind: Kind, item_id: uuid.UUID, text: str) -> Entry:
        return Entry(kind, item_id, group.user_id, group.id, text)

    def _open(self, table: str, column: str, row_id: uuid.UUID, sealed: Sealed) -> str:
        return EncryptedText.open(
            self._keys, table=table, column=column, row_id=row_id, sealed=sealed
        )
