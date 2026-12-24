"""Purge of a conversation (D9, C2 purge policy, G33).

The order is fixed: (1) one transaction deletes the conversation with every row below it, and
the trigger queues the names of the objects; (2) after the commit a job removes the bytes from
q/ and c/; (3) the wrapped keys went with the rows, and the open keys are dropped from memory,
so copies of the bytes cannot be read any more; (4) the audit event is appended. The caller
removes the words of the conversation from the lexical index (ChatService.purge_conversation);
after a purge by pfctl the index notices the missing rows before its next search.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent, AuditSink
from app.services.files.jobs import JobSender
from app.services.files.store import JOB_PURGE


class PurgeStore(Protocol):
    async def purge_conversation(
        self, conversation_id: uuid.UUID, user_id: uuid.UUID | None
    ) -> bool: ...


@dataclass(frozen=True)
class ConversationPurger:
    store: PurgeStore
    jobs: JobSender
    keys: KeyService
    audit: AuditSink

    async def purge(
        self,
        conversation_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        actor: uuid.UUID | None = None,
    ) -> None:
        """404 when there is no such conversation (of this user, when one is given)."""
        if not await self.store.purge_conversation(conversation_id, user_id):
            raise ApiError(404, "NOT_FOUND")
        self.keys.forget_conversation(conversation_id)
        try:
            # The worker forgets the key as well. A lost job is made up for by reconciliation.
            await self.jobs.send(JOB_PURGE, {"conversation_id": str(conversation_id)})
        finally:
            event = AuditEvent(Action.CONVERSATION_PURGED, actor, target=str(conversation_id))
            await self.audit.append(event)
