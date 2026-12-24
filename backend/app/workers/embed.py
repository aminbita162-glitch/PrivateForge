"""Embedding jobs and the socket for questions (Phase 13 D1).

document.embed gives the chunks of one document, or all memory items, their vectors. It does a
limited number per run and queues itself again, so an upload does not wait for a long document.
vectors.refresh runs at the start and every ten minutes: it finds rows without a vector of the
configured model, after a change of the model or a lost job.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.crypto.columns import EncryptedText
from app.core.crypto.registry import KeyService
from app.services.files.store import JOB_EMBED, JOB_REFRESH
from app.services.rag.questions import MAX_QUESTION_CHARS
from app.services.rag.store import SealedText, VectorStore
from app.workers.embedhost import EncoderError, EncoderHost
from app.workers.queue import Handler, JobContext, RetryableJobError

#: Rows of one run of a job.
PER_JOB: Final = 32
#: Documents that one refresh queues.
PER_REFRESH: Final = 100
_REQUEST_LIMIT: Final = MAX_QUESTION_CHARS * 12 + 1000
_REQUEST_S: Final = 5.0

log = structlog.get_logger("worker.embedding")


@dataclass(frozen=True)
class Embedder:
    host: EncoderHost
    vectors: VectorStore

    def handlers(self) -> dict[str, Handler]:
        return {JOB_EMBED: self.embed, JOB_REFRESH: self.refresh}

    async def embed(self, context: JobContext) -> None:
        if not self.host.available:
            return  # The refresh finds these rows when the model is there.
        try:
            document = context.payload.get("document_id")
            if document is None:
                more = await self._memory(context.keys)
            else:
                more = await self._document(context.keys, uuid.UUID(str(document)))
        except (EncoderError, SQLAlchemyError, ConnectionError) as exc:
            raise RetryableJobError from exc
        if more:
            await context.jobs.send(JOB_EMBED, context.payload)

    async def _document(self, keys: KeyService, document_id: uuid.UUID) -> bool:
        model = self.host.model.name
        rows = await self.vectors.stale_chunks(document_id, model, PER_JOB)
        scope = rows[0].conversation_id if rows else None
        if scope is not None and await keys.load_conversation(scope) is None:
            return False  # Purged in the meantime.
        for row in rows:
            # One at a time: a question that arrives meanwhile waits for one text only.
            vector = await self._vector(keys, "doc_chunks", "text_enc", row)
            await self.vectors.set_chunk_vectors(model, {row.id: vector})
        return len(rows) == PER_JOB

    async def _memory(self, keys: KeyService) -> bool:
        model = self.host.model.name
        rows = await self.vectors.stale_memory(model, PER_JOB)
        for row in rows:
            vector = await self._vector(keys, "memory_items", "content_enc", row)
            await self.vectors.set_memory_vectors(model, {row.id: vector})
        return len(rows) == PER_JOB

    async def _vector(self, keys: KeyService, table: str, column: str, row: SealedText) -> bytes:
        text = EncryptedText.open(
            keys, table=table, column=column, row_id=row.id, sealed=row.text_enc
        )
        return (await self.host.encode([text]))[0]

    async def refresh(self, context: JobContext) -> None:
        if not self.host.available:
            log.warning("embedding.model_missing", model=self.host.model.name)
            return
        if await context.queue.queue_depth((JOB_EMBED,)):
            return
        model = self.host.model.name
        for document_id in await self.vectors.stale_documents(model, PER_REFRESH):
            await context.jobs.send(JOB_EMBED, {"document_id": str(document_id)})
        if await self.vectors.stale_memory(model, 1):
            await context.jobs.send(JOB_EMBED, {})


def alone(host: EncoderHost, handler: Handler) -> Handler:
    """A handler that needs the memory of the model for itself."""

    async def run(context: JobContext) -> None:
        async with host.paused():
            await handler(context)

    return run


def one_at_a_time(lock: asyncio.Lock, handler: Handler) -> Handler:
    """Two pictures at once would not fit into the memory of the worker."""

    async def run(context: JobContext) -> None:
        async with lock:
            await handler(context)

    return run


class QuestionServer:
    """Answers app.services.rag.questions; the socket is on a tmpfs that only both services see."""

    def __init__(self, host: EncoderHost, path: Path) -> None:
        self._host = host
        self._path = path
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._path.unlink(missing_ok=True)
        self._server = await asyncio.start_unix_server(
            self._answer, self._path, limit=_REQUEST_LIMIT
        )
        # The directory gives the shared group (compose volume); others have no access to it.
        self._path.chmod(0o660)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            self._path.unlink(missing_ok=True)

    async def _answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(_REQUEST_S):
                request = json.loads(await reader.readline())
            for vector in await self._vectors(request):
                writer.write(vector)
            await writer.drain()
        except (OSError, ValueError, TimeoutError, EncoderError) as exc:
            log.warning("embedding.question_refused", error_type=type(exc).__name__)
        finally:
            writer.close()

    async def _vectors(self, request: object) -> Sequence[bytes]:
        if not isinstance(request, dict) or request.get("model") != self._host.model.name:
            raise ValueError
        text = request.get("text")
        if not isinstance(text, str) or not self._host.available:
            raise ValueError
        return await self._host.encode([text], question=True)
