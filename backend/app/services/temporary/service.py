"""Temporary chats (Phase 13 D7): each one is a closed world in the memory of this process.

A world has its own random keys, its own stores and its own directory on a tmpfs, around the
same chat service, privacy gateway, budget and providers as every other conversation. Ending it
means: stop the answers, forget the keys, remove the directory. Nothing of it is in the
database except the egress and usage rows, which hold no content and no id of the chat.
It ends when the tab is closed, after 30 minutes without a request, and with the process.
"""

from __future__ import annotations

import secrets
import shutil
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

import structlog

from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.core.timing import Sleep
from app.services.chat.conversations import ConversationView
from app.services.chat.service import ChatParts, ChatService
from app.services.files.attachments import AttachmentService
from app.services.files.vault import Vault
from app.services.privacy.approvals import ApprovalService
from app.services.privacy.pseudonyms import PseudonymService
from app.services.temporary.files import TemporaryFileParts, TemporaryFiles
from app.services.temporary.stores import (
    RamApprovals,
    RamChatStore,
    RamDocumentStore,
    RamFileStore,
    RamPseudonyms,
    throwaway_keys,
)
from app.services.temporary.worker import FileWorker

IDLE_S: Final = 30 * 60.0
SWEEP_S: Final = 15.0
#: Chats at the same time; bounds the memory together with the limit for files.
MAX_CHATS: Final = 8

log = structlog.get_logger("app.temporary")


@dataclass
class TemporaryChat:
    """One world."""

    user_id: uuid.UUID
    conversation_id: uuid.UUID
    chat: ChatService
    files: TemporaryFiles
    directory: Path
    keys: KeyService = field(repr=False)
    store: RamChatStore = field(repr=False)
    file_store: RamFileStore = field(repr=False)
    approvals: RamApprovals = field(repr=False)
    used_at: float = 0.0

    def holds(self, item_id: uuid.UUID) -> bool:
        """True for the conversation, its messages, files and approvals."""
        rows = (self.store.message_rows, self.file_store.rows, self.approvals.rows)
        return item_id == self.conversation_id or any(item_id in part for part in rows)


@dataclass(frozen=True)
class TemporaryParts:
    #: The parts of the process chat service; storage and keys are replaced.
    chat: ChatParts
    #: On a tmpfs; everything in it belongs to this class.
    directory: Path
    worker: FileWorker
    detector: Callable[[bytes], str]


class TemporaryChats:
    def __init__(self, parts: TemporaryParts) -> None:
        self._parts = parts
        self._clock = parts.chat.clock
        self._chats: dict[uuid.UUID, TemporaryChat] = {}

    def __len__(self) -> int:
        return len(self._chats)

    async def create(
        self,
        user_id: uuid.UUID,
        *,
        title: str | None,
        sensitivity: str | None,
        profile_id: uuid.UUID | None,
    ) -> ConversationView:
        if len(self._chats) >= MAX_CHATS:
            raise ApiError(429, "TOO_MANY_TEMPORARY_CHATS")
        world = await self._world(user_id)
        view = await world.chat.conversations.create(
            user_id, title=title, sensitivity=sensitivity, profile_id=profile_id
        )
        world.conversation_id = view.row.id
        self._chats[view.row.id] = world
        return view

    async def _world(self, user_id: uuid.UUID) -> TemporaryChat:
        base, keys = self._parts.chat, await throwaway_keys()
        store, documents, approvals = RamChatStore(), RamDocumentStore(), RamApprovals()
        file_store = RamFileStore(store)
        directory = self._parts.directory / secrets.token_hex(16)
        vault = Vault(directory, keys)
        gateway = base.gateway.for_temporary_chat(
            PseudonymService(RamPseudonyms(), keys),
            ApprovalService(approvals, base.clock, base.new_id),
            store,
        )
        chat = ChatService(
            replace(
                base,
                store=store,
                keys=keys,
                gateway=gateway,
                attachments=AttachmentService(file_store, documents, keys, vault),
                purger=None,
                background_jobs=False,
            )
        )
        files = TemporaryFiles(
            TemporaryFileParts(
                store=file_store,
                documents=documents,
                worker=self._parts.worker,
                keys=keys,
                vault=vault,
                clock=base.clock,
                new_id=base.new_id,
                detector=self._parts.detector,
            )
        )
        return TemporaryChat(
            user_id=user_id,
            conversation_id=uuid.UUID(int=0),
            chat=chat,
            files=files,
            directory=directory,
            keys=keys,
            store=store,
            file_store=file_store,
            approvals=approvals,
            used_at=self._clock.monotonic(),
        )

    def find(self, user_id: uuid.UUID, ids: Iterable[uuid.UUID]) -> TemporaryChat | None:
        """The chat of this user that one of the ids belongs to; the request keeps it alive."""
        wanted = list(ids)
        for world in self._chats.values():
            if world.user_id == user_id and any(world.holds(item) for item in wanted):
                world.used_at = self._clock.monotonic()
                return world
        return None

    # -- the end ---------------------------------------------------------------

    async def drop(self, conversation_id: uuid.UUID) -> None:
        world = self._chats.pop(conversation_id, None)
        if world is None:
            return
        try:
            await world.files.close()
            await world.chat.shutdown()
        finally:
            world.keys.lock()
            shutil.rmtree(world.directory, ignore_errors=True)
        log.info("temporary.ended", left=len(self._chats))

    async def sweep(self) -> None:
        """End every chat without a request for 30 minutes; a running answer counts as one."""
        now = self._clock.monotonic()
        for world in list(self._chats.values()):
            if world.chat.busy:
                world.used_at = now
            elif now - world.used_at >= IDLE_S:
                await self.drop(world.conversation_id)

    async def run(self, sleep: Sleep) -> None:
        # Only a crash can leave something here, and only until the container is started again.
        shutil.rmtree(self._parts.directory, ignore_errors=True)
        while True:
            await sleep(SWEEP_S)
            await self.sweep()

    async def close(self) -> None:
        for conversation_id in list(self._chats):
            await self.drop(conversation_id)
