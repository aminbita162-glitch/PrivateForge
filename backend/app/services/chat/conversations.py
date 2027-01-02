"""Conversation CRUD, message tree and search (Phase 7 D2)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Final

from app.core.clock import Clock
from app.core.errors import ApiError
from app.services.chat.recovery import restore_recovery_point
from app.services.chat.states import TERMINAL, Status
from app.services.chat.store import (
    ChatStore,
    ConversationRecord,
    MessageRecord,
    ProjectDefaults,
    RecoveryPoint,
)
from app.services.chat.vault import Vault
from app.services.privacy.redaction import Redactor
from app.services.providers.registry import ProfileStore
from app.services.rag.analyzer import tokens
from app.services.rag.index import IndexKeeper
from app.services.rag.lexical import Kind, Query
from app.services.router.policy import level
from app.services.usersettings import SettingsReader

SEARCH_LIMIT: Final = 50
#: Characters of context on each side of a hit.
SNIPPET_CHARS: Final = 60
_WORD: Final = re.compile(r"\S+")


@dataclass(frozen=True)
class ConversationView:
    row: ConversationRecord
    title: str | None


@dataclass(frozen=True)
class MessageView:
    row: MessageRecord
    content: str
    #: Number of files of a question.
    attachments: int = 0


@dataclass(frozen=True)
class SearchHit:
    """A match in a title (message_id None) or in a message."""

    conversation_id: uuid.UUID
    message_id: uuid.UUID | None
    title: str | None
    snippet: str


def snippet(text: str, query: str) -> str:
    """The text around the first word that the query found."""
    words = tokens(query)
    for found in _WORD.finditer(text):
        here = tokens(found.group())
        if any(word in words or word.startswith(words[-1]) for word in here):
            return text[max(0, found.start() - SNIPPET_CHARS) : found.end() + SNIPPET_CHARS]
    return text[: 2 * SNIPPET_CHARS]


@dataclass(frozen=True)
class ConversationParts:
    """Collaborators of the service."""

    store: ChatStore
    vault: Vault
    redactor: Redactor
    profiles: ProfileStore
    clock: Clock
    new_id: Callable[[], uuid.UUID]
    #: Default sensitivity of the user.
    settings: SettingsReader
    #: Words of titles and messages; None without a search.
    index: IndexKeeper | None = None


class ConversationService:
    def __init__(self, parts: ConversationParts) -> None:
        self._store = parts.store
        self._redactor = parts.redactor
        self._vault = parts.vault
        self._profiles = parts.profiles
        self._clock = parts.clock
        self._new_id = parts.new_id
        self._index = parts.index
        self._settings = parts.settings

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
        sensitivity: str | None,
        profile_id: uuid.UUID | None,
        project_id: uuid.UUID | None = None,
    ) -> ConversationView:
        await self._check_profile(profile_id)
        project = await self._project(user_id, project_id)
        if sensitivity is None:
            sensitivity = (
                await self.default_sensitivity(user_id) if project is None else project.sensitivity
            )
        if project is not None:
            if level(sensitivity) < level(project.sensitivity):
                raise ApiError(409, "SENSITIVITY_BELOW_PROJECT")
            profile_id = profile_id or project.profile_id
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
            project_id=project_id,
        )
        # The row comes first: its key refers to it, and the title needs the key.
        await self._store.insert_conversation(row)
        # The project may have been raised since it was read.
        row = await self._lifted(row)
        dek_id = await self._vault.dek(row.id)
        if title is not None:
            sealed = await self._vault.seal_title(dek_id, row.id, title)
            await self._store.update_conversation(row.id, {"title_enc": sealed})
            row = replace(row, title_enc=sealed)
        return ConversationView(row, title)

    async def add_source_prompt(self, view: ConversationView, prompt: str) -> ConversationView:
        """The first message of a new project chat; it is stored and not sent."""
        text = (await self._redactor.mask_secrets(prompt)).text
        dek_id = await self._vault.dek(view.row.id)
        now, message_id = self._clock.now(), self._new_id()
        first = MessageRecord(
            id=message_id,
            conversation_id=view.row.id,
            parent_id=None,
            branch_index=0,
            role="user",
            content_enc=await self._vault.seal_content(dek_id, message_id, text),
            key_version=self._vault.key_version(dek_id),
            status=Status.COMPLETED.value,
            created_at=now,
            completed_at=now,
        )
        await self._store.insert_first_message(first)
        return replace(view, row=replace(view.row, active_leaf_id=message_id))

    async def default_sensitivity(self, user_id: uuid.UUID) -> str:
        return (await self._settings.get(user_id)).default_sensitivity

    async def get(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> ConversationView:
        return await self._view(await self.record(user_id, conversation_id))

    async def all(self, user_id: uuid.UUID) -> list[ConversationView]:
        return [await self._view(row) for row in await self._store.conversations(user_id)]

    async def recent_recovery_points(self, user_id: uuid.UUID, limit: int) -> list[RecoveryPoint]:
        return await self._store.recent_recovery_points(user_id, limit)

    async def restore_recovery_point(
        self, user_id: uuid.UUID, point_id: uuid.UUID
    ) -> RecoveryPoint:
        return await restore_recovery_point(self._store, user_id, point_id)

    async def update(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, changes: Mapping[str, object]
    ) -> ConversationView:
        """`changes`: title, pinned, archived, model_profile_id, active_leaf_id, sensitivity,
        project_id."""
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
        project_id = values.get("project_id")
        if isinstance(project_id, uuid.UUID):
            await self._project(user_id, project_id)
        if values:
            await self._store.update_conversation(row.id, values)
        await self._lifted(await self.record(user_id, conversation_id))
        return await self.get(user_id, conversation_id)

    async def _project(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> ProjectDefaults | None:
        if project_id is None:
            return None
        project = await self._store.project_defaults(user_id, project_id)
        if project is None:
            raise ApiError(404, "NOT_FOUND")
        return project

    async def _lifted(self, row: ConversationRecord) -> ConversationRecord:
        """A conversation is never less sensitive than its project (Phase 13 D5)."""
        project = await self._project(row.user_id, row.project_id)
        if project is None or level(row.sensitivity) >= level(project.sensitivity):
            return row
        await self._raise(row, project.sensitivity)
        return replace(row, sensitivity=project.sensitivity)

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
        await self.unindex(row.id)

    async def unindex(self, conversation_id: uuid.UUID) -> None:
        """The words of a deleted conversation leave the search at once."""
        if self._index is not None:
            await self._index.forget(conversation_id)

    async def tree(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> list[MessageView]:
        row = await self.record(user_id, conversation_id)
        await self._vault.dek(row.id)
        rows = await self._store.messages(row.id)
        files = await self._store.attachments(row.id)
        return [
            MessageView(message, self._vault.content(message), len(files.get(message.id, ())))
            for message in rows
        ]

    async def archive_output(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, message_id: uuid.UUID
    ) -> str:
        row = await self._store.message(user_id, message_id)
        if row is None or row.conversation_id != conversation_id or row.role != "assistant":
            raise ApiError(404, "NOT_FOUND")
        if row.state not in TERMINAL:
            raise ApiError(409, "MESSAGE_NOT_FINISHED")
        await self._vault.dek(conversation_id)
        return self._vault.content(row)

    async def search(self, user_id: uuid.UUID, query: str) -> list[SearchHit]:
        """Titles and messages with every word of the query; the last one may be unfinished."""
        if self._index is None:
            raise ApiError(503, "SERVICE_UNAVAILABLE")
        kinds = (Kind.TITLE, Kind.MESSAGE)
        wanted = Query(query, user_id, kinds, SEARCH_LIMIT, every_word=True)
        hits: list[SearchHit] = []
        for hit in await self._index.search(wanted):
            conversation = await self._store.conversation(user_id, hit.group)
            if conversation is None:
                continue
            title = (await self._view(conversation)).title
            text, message_id = title or "", None
            if hit.kind is Kind.MESSAGE:
                message = await self._store.message(user_id, hit.id)
                if message is None:
                    continue
                text, message_id = self._vault.content(message), message.id
            hits.append(SearchHit(conversation.id, message_id, title, snippet(text, query)))
        return hits

    async def _check_profile(self, profile_id: uuid.UUID | None) -> None:
        if profile_id is not None and await self._profiles.get(profile_id) is None:
            raise ApiError(422, "MODEL_UNKNOWN")
