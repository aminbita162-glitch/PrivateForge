"""Handlers of the worker queue: purge and vault reconciliation (C8 D3, D9).

object.purge: the rows are already deleted (the AFTER DELETE trigger queued the
object keys); this handler removes the bytes from q/ and c/. Idempotent: an
object whose bytes are already gone is a success.

vault.reconcile: heals a crash between a byte copy and its row update. Objects
that no row names are removed, PENDING files without a job get a new one, and
files that stay PENDING for more than an hour become ERROR (C8).

retention.cleanup: removes rows that only help to resume or repeat a request (C2).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Final, Protocol

import structlog

from app.services.files.store import (
    JOB_CLEANUP,
    JOB_PROCESS,
    JOB_PURGE,
    JOB_RECONCILE,
    PARSE_ERROR,
    PARSE_PENDING,
    SCAN_ERROR,
    SCAN_PENDING,
)
from app.services.files.vault import Vault
from app.workers.queue import Handler, JobContext

#: A PENDING file older than this has lost its job when no job is waiting.
LOST_JOB_AFTER: Final = timedelta(seconds=60)
#: C8: PENDING for more than an hour is an ERROR.
PENDING_LIMIT: Final = timedelta(hours=1)
#: An upload writes bytes first and the row second; younger objects are left alone.
ORPHAN_AGE: Final = timedelta(minutes=10)
#: Object keys drained per round.
PURGE_BATCH: Final = 100

log = structlog.get_logger("worker.retention")


class Cleaner(Protocol):
    async def clean(self, now: datetime) -> Mapping[str, int]:
        """Delete what has expired; numbers by table."""
        ...


def cleanup_handlers(cleaner: Cleaner) -> dict[str, Handler]:
    async def cleanup(context: JobContext) -> None:
        removed = await cleaner.clean(context.clock.now())
        log.info("retention.cleaned", removed=dict(removed))

    return {JOB_CLEANUP: cleanup}


def build_handlers(vault: Vault) -> dict[str, Handler]:
    """The housekeeping handlers, closed over the vault they serve."""

    async def purge(context: JobContext) -> None:
        purged = context.payload.get("conversation_id")
        if purged is not None:
            # The rows with the wrapped key are gone; this process must not keep the open one.
            context.keys.forget_conversation(uuid.UUID(str(purged)))
        while keys := await context.files.purge_queue(PURGE_BATCH):
            for key in keys:
                vault.remove(key)
            # Bytes first: a crash in between only repeats an idempotent removal.
            await context.files.purged(keys)

    async def reconcile(context: JobContext) -> None:
        now = context.clock.now()
        await purge(context)
        known = set(await context.files.object_keys())
        for orphan in vault.orphan_copies(known, now - ORPHAN_AGE):
            vault.remove(orphan)
        waiting = await context.queue.queue_depth((JOB_PROCESS,))
        for row in await context.files.pending_files(now - LOST_JOB_AFTER):
            if row.created_at < now - PENDING_LIMIT:
                await context.files.set_scan(row.id, SCAN_PENDING, SCAN_ERROR)
                await context.files.set_parse(row.id, PARSE_PENDING, PARSE_ERROR)
            elif not waiting:
                await context.jobs.send(JOB_PROCESS, {"file_id": str(row.id)})

    return {JOB_PURGE: purge, JOB_RECONCILE: reconcile}
