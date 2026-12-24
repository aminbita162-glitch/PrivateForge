"""Vector of a question: asked from the worker over a socket on a shared tmpfs (Phase 13 D1).

Embedding runs in the worker only, but a question cannot wait for the job queue. One request per
connection: a JSON line {"model": ..., "text": ...}; the answer is one packed vector, or nothing
when the worker has no memory for the model at that moment. Retrieval then uses words only.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Final, Protocol

import structlog

from app.services.rag.embedding import VECTOR_BYTES, EmbeddingModel, unpack

#: The end of a very long message; the model reads no more than this anyway.
MAX_QUESTION_CHARS: Final = 4000
_TIMEOUT_S: Final = 5.0

log = structlog.get_logger("app.rag")


class Questions(Protocol):
    model: EmbeddingModel

    async def vector(self, text: str) -> bytes | None: ...


class SocketQuestions:
    def __init__(self, model: EmbeddingModel, path: Path, timeout_s: float = _TIMEOUT_S) -> None:
        self.model = model
        self._path = path
        self._timeout_s = timeout_s

    async def vector(self, text: str) -> bytes | None:
        try:
            async with asyncio.timeout(self._timeout_s):
                raw = await self._ask(text[-MAX_QUESTION_CHARS:])
            unpack(raw)
        except (OSError, EOFError, TimeoutError, ValueError) as exc:
            log.warning("rag.question_without_vector", error_type=type(exc).__name__)
            return None
        return raw

    async def _ask(self, text: str) -> bytes:
        reader, writer = await asyncio.open_unix_connection(self._path)
        try:
            writer.write(json.dumps({"model": self.model.name, "text": text}).encode() + b"\n")
            await writer.drain()
            return await reader.readexactly(VECTOR_BYTES)
        finally:
            writer.close()
