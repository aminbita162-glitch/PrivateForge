"""Conversation CRUD, message tree and search (Phase 7 D2)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Final

from app.core.clock import Clock
from app.core.errors import ApiError
from app.services.chat.store import ChatStore, ConversationRecord, MessageRecord
from app.services.chat.vault import Vault
from app.services.privacy.redaction import Redactor
from app.services.providers.registry import ProfileStore
from app.services.router.policy import level

SEARCH_LIMIT: Final = 50
#: Characters of context on each side of a hit.
SNIPPET_CHARS: Final = 60


@dataclass(frozen=True)
class ConversationView:
    row: ConversationRecord
    title: str | None


@dataclass(frozen=True)
class MessageView:
    row: MessageRecord
    content: str


@dataclass(frozen=True)
class SearchHit:
    """A match in a title (message_id None) or in a message."""

    conversation_id: uuid.UUID
    message_id: uuid.UUID | None
    title: str | None
    snippet: str


def snippet(text: str, query: str) -> str | None:
    """The text around the first case-insensitive match."""
    at = text.casefold().find(query)
    if at < 0:
        return None
    return text[max(0, at - SNIPPET_CHARS) : at + len(query) + SNIPPET_CHARS]


@dataclass(frozen=True)
class ConversationParts:
    """Collaborators of the service."""

    store: ChatStore
    vault: Vault
    redactor: Redactor
    profiles: ProfileStore
    clock: Clock
    new_id: Callable[[], uuid.UUID]


class ConversationService:
    def __init__(self, parts: ConversationParts) -> None:
        self._store = parts.store
        self._redactor = parts.redactor
        self._vault = parts.vault
        self._profiles = parts.profiles
        self._clock = parts.clock
        self._new_id = parts.new_id

    async def record(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> ConversationRecord:
        row = await self._store.conversation(user_id, conversation_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND")
        return row

    async def _view(self, row: ConversationRecord) -> ConversationView:
        await self._vault.dek(row.id)
        return ConversationView(row, self._vault.title(row))

    async def create(
        self,
        user_id: uuid.UUID,
        *,
        title: str | None,
        sensitivity: str,
        profile_id: uuid.UUID | None,
    ) -> ConversationView:
        await self._check_profile(profile_id)
        if title is not None:
            title = (await self._redactor.mask_secrets(title)).text
        now = self._clock.now()
        row = ConversationRecord(
            id=self._new_id(),
            user_id=user_id,
            sensitivity=sensitivity,
            created_at=now,
            updated_at=now,
            model_profile_id=profile_id,
        )
        # The row comes first: its key refers to it, and the title needs the key.
        await self._store.insert_conversation(row)
        dek_id = await self._vault.dek(row.id)
        if title is not None:
            sealed = await self._vault.seal_title(dek_id, row.id, title)
            await self._store.update_conversation(row.id, {"title_enc": sealed})
            row = replace(row, title_enc=sealed)
        return ConversationView(row, title)

    async def get(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> ConversationView:
        return await self._view(await self.record(user_id, conversation_id))

    async def all(self, user_id: uuid.UUID) -> list[ConversationView]:
        return [await self._view(row) for row in await self._store.conversations(user_id)]

    async def update(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, changes: Mapping[str, object]
    ) -> ConversationView:
        """`changes`: title, pinned, archived, model_profile_id, active_leaf_id, sensitivity."""
        row = await self.record(user_id, conversation_id)
        values = dict(changes)
        sensitivity = values.pop("sensitivity", None)
        if isinstance(sensitivity, str):
            await self._raise(row, sensitivity)
        if "title" in values:
            title = values.pop("title")
            if isinstance(title, str):
                title = (await self._redactor.mask_secrets(title)).text
            dek_id = await self._vault.dek(row.id)
            values["title_enc"] = (
                await self._vault.seal_title(dek_id, row.id, title)
                if isinstance(title, str)
                else None
            )
        profile_id = values.get("model_profile_id")
        if isinstance(profile_id, uuid.UUID):
            await self._check_profile(profile_id)
        leaf = values.get("active_leaf_id")
        if leaf is not None and all(
            message.id != leaf for message in await self._store.messages(row.id)
        ):
            raise ApiError(404, "NOT_FOUND")
        if values:
            await self._store.update_conversation(row.id, values)
        return await self.get(user_id, conversation_id)

    async def _raise(self, row: ConversationRecord, sensitivity: str) -> None:
        """A sensitivity can only be raised (C7)."""
        if level(sensitivity) < level(row.sensitivity):
            raise ApiError(409, "SENSITIVITY_CANNOT_BE_LOWERED")
        if not await self._store.raise_sensitivity(row.id, row.sensitivity, sensitivity):
            raise ApiError(409, "CONFLICT")

    async def delete(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> None:
        """Mark as deleted; the purge job removes rows and keys later (C2)."""
        row = await self.record(user_id, conversation_id)
        await self._store.update_conversation(row.id, {"deleted_at": self._clock.now()})
        self._vault.forget(row.id)

    async def tree(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> list[MessageView]:
        row = await self.record(user_id, conversation_id)
        await self._vault.dek(row.id)
        rows = await self._store.messages(row.id)
        return [MessageView(message, self._vault.content(message)) for message in rows]

    async def search(self, user_id: uuid.UUID, query: str) -> list[SearchHit]:
        """Decrypt and scan in memory; the index arrives in Phase 13."""
        needle = query.casefold()
        hits: list[SearchHit] = []
        for conversation in await self.all(user_id):
            title = conversation.title
            found = snippet(title or "", needle)
            if found is not None:
                hits.append(SearchHit(conversation.row.id, None, title, found))
            for message in await self._store.messages(conversation.row.id):
                found = snippet(self._vault.content(message), needle)
                if found is not None:
                    hits.append(SearchHit(conversation.row.id, message.id, title, found))
            if len(hits) >= SEARCH_LIMIT:
                break
            # Decryption is CPU work: running streams get their turn in between.
            await asyncio.sleep(0)
        return hits[:SEARCH_LIMIT]

    async def _check_profile(self, profile_id: uuid.UUID | None) -> None:
        if profile_id is not None and await self._profiles.get(profile_id) is None:
            raise ApiError(422, "MODEL_UNKNOWN")
