"""What the application itself does for an executed operation: global purge and TOTP disable."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from app.core.crypto.registry import KeyService
from app.services.files.jobs import JobSender
from app.services.files.store import JOB_PURGE


class ContentStore(Protocol):
    async def conversation_ids(self, user_id: uuid.UUID) -> list[uuid.UUID]:
        """Also those that are only marked as deleted."""
        ...

    async def purge_content(self, user_id: uuid.UUID, actor: uuid.UUID | None) -> dict[str, int]:
        """Every conversation, file, document, project and memory item, in one transaction."""
        ...


@dataclass(frozen=True)
class ContentPurger:
    """The purge of one conversation (app.services.files.purge) for everything at once.

    Account, settings, usage and the audit chains stay: they hold no content.
    """

    store: ContentStore
    jobs: JobSender
    keys: KeyService

    async def purge(self, user_id: uuid.UUID, actor: uuid.UUID | None) -> list[uuid.UUID]:
        """The ids of the conversations that are gone; their keys went with the rows."""
        ids = await self.store.conversation_ids(user_id)
        await self.store.purge_content(user_id, actor)
        for conversation_id in ids:
            self.keys.forget_conversation(conversation_id)
            # The worker drops its keys as well; every such job also removes queued bytes.
            await self.jobs.send(JOB_PURGE, {"conversation_id": str(conversation_id)})
        await self.jobs.send(JOB_PURGE, {})
        return ids
