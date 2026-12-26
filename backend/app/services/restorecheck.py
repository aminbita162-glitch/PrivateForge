"""Is a restored installation whole (Phase 16 D3)? Used by the restore drill, `pfctl restore-check`.

Conversations and files are picked at random and opened with the keys of the escrow, and the
lexical index is built from nothing. The answer has numbers only.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from typing import Final, Protocol

from app.core.crypto.aead import CryptoError
from app.core.crypto.registry import KeyService
from app.services.chat.store import ChatStore
from app.services.chat.vault import Vault as TextVault
from app.services.files.store import FileRecord
from app.services.files.vault import Vault, VaultError
from app.services.rag.index import IndexKeeper
from app.services.rag.store import IndexSource

INDEX_BYTES: Final = 512 << 20


class RestoreError(Exception):
    """Something could not be opened; says what kind, never what it was."""


class SampleStore(Protocol):
    async def conversations(self, limit: int) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """(user, conversation), chosen at random; none that is marked as deleted."""
        ...

    async def files(self, limit: int) -> list[FileRecord]:
        """Clean files, chosen at random."""
        ...


@dataclass(frozen=True)
class Result:
    conversations: int
    messages: int
    files: int
    index_entries: int


@dataclass(frozen=True)
class RestoreCheck:
    samples: SampleStore
    chat: ChatStore
    index: IndexSource
    keys: KeyService
    vault: Vault

    async def run(self, limit: int) -> Result:
        chosen = await self.samples.conversations(limit)
        messages = 0
        for user_id, conversation_id in chosen:
            try:
                messages += await self._conversation(user_id, conversation_id)
            except CryptoError:
                raise RestoreError("a conversation cannot be decrypted") from None
        files = await self.samples.files(limit)
        for row in files:
            await self._file(row)
        keeper = IndexKeeper(self.index, self.keys, INDEX_BYTES)
        try:
            await keeper.refresh()
        except CryptoError:
            raise RestoreError("the lexical index cannot be built") from None
        return Result(len(chosen), messages, len(files), len(keeper))

    async def _conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> int:
        texts = TextVault(self.keys)
        await texts.dek(conversation_id)
        row = await self.chat.conversation(user_id, conversation_id)
        if row is not None:
            texts.title(row)
        messages = await self.chat.messages(conversation_id)
        for message in messages:
            texts.content(message)
        return len(messages)

    async def _file(self, row: FileRecord) -> None:
        try:
            if row.conversation_id is not None:
                await self.keys.load_conversation(row.conversation_id)
            content = await asyncio.to_thread(self.vault.read_bytes, row.id, row.object_key)
        except (VaultError, CryptoError, OSError):
            raise RestoreError("a file is missing or cannot be decrypted") from None
        if hashlib.sha256(content).digest() != row.sha256:
            raise RestoreError("a file has another content")
