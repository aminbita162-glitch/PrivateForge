"""Sealed job payloads (D2): the payload is bound to the id of its jobs row."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from app.core.clock import Clock
from app.core.crypto.columns import ColumnRef, EncryptedJSON, JSONValue
from app.core.crypto.registry import KeyService
from app.services.files.store import JobQueue


@dataclass(frozen=True)
class JobSender:
    queue: JobQueue
    keys: KeyService
    clock: Clock
    new_id: Callable[[], uuid.UUID]

    async def send(self, kind: str, payload: dict[str, JSONValue]) -> None:
        """Seal `payload` with DEK_global and queue the job; it holds ids, never content."""
        job_id = self.new_id()
        ref = ColumnRef("jobs", "payload_enc", job_id, self.keys.active_global())
        sealed = await EncryptedJSON.seal(self.keys, ref, payload)
        await self.queue.enqueue(job_id, kind=kind, payload_enc=sealed, run_at=self.clock.now())
