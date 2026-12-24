"""The embedding model in a child process of the worker (Phase 13 D1).

The model needs most of the memory of the worker (C8: 1 GB), and so does the text recognition of
a picture. A child process can be ended to give everything back: the worker stops it before a
file job and it starts again with the next text. The child gets no secret and no setting.

Protocol on stdin and stdout: one JSON line {"question": bool, "texts": [...]}, then the vectors
back to back. The first byte of the child says that the model is loaded.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import signal
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

import structlog

from app.services.rag.embedding import FAKE, MODELS, VECTOR_BYTES
from app.workers.encoder import MODEL_FILE, TOKENIZER_FILE, WEIGHTS_FILE, Encoder, load
from app.workers.sandbox import SandboxSpec, limit_argv, sandbox_env

_READY: Final = b"R"
_LOAD_S: Final = 120.0
_ENCODE_S: Final = 120.0
_MAX_LINE: Final = 4 * 1024 * 1024
#: The child lives as long as the worker, so its CPU limit is only a last resort.
_LIMITS: Final = SandboxSpec(
    timeout_s=0, memory_bytes=4 * 1024**3, cpu_seconds=30 * 24 * 3600, max_processes=128
)

log = structlog.get_logger("worker.embedding")


class EncoderError(Exception):
    """The model gave no vector; carries no text."""


class EncoderBusyError(EncoderError):
    """A file job has the memory now."""


class EncoderHost:
    """Starts the child on demand and talks to it, one request at a time."""

    def __init__(self, model: str, directory: Path) -> None:
        self.model = MODELS[model]
        self._directory = directory / model
        self._child: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        #: File jobs that wait for the memory or have it.
        self._paused = 0

    @property
    def available(self) -> bool:
        files = (self._directory / name for name in (MODEL_FILE, WEIGHTS_FILE, TOKENIZER_FILE))
        return self.model is FAKE or all(file.is_file() for file in files)

    async def encode(self, texts: Sequence[str], *, question: bool = False) -> list[bytes]:
        if self._paused:
            raise EncoderBusyError
        async with self._lock:
            try:
                child = await self._running()
                line = json.dumps({"question": question, "texts": list(texts)}) + "\n"
                async with asyncio.timeout(_ENCODE_S):
                    raw = await _ask(child, line.encode(), len(texts) * VECTOR_BYTES)
            except (OSError, EOFError, TimeoutError) as exc:
                await self._stop()
                raise EncoderError from exc
            except asyncio.CancelledError:
                # An answer nobody reads would be taken for the answer to the next request.
                await self._stop()
                raise
        return [raw[at : at + VECTOR_BYTES] for at in range(0, len(raw), VECTOR_BYTES)]

    @asynccontextmanager
    async def paused(self) -> AsyncIterator[None]:
        """No model in memory inside of this block; requests are refused at once."""
        self._paused += 1
        try:
            async with self._lock:
                await self._stop()
                yield
        finally:
            self._paused -= 1

    async def close(self) -> None:
        async with self._lock:
            await self._stop()

    async def _running(self) -> asyncio.subprocess.Process:
        if self._child is not None and self._child.returncode is None:
            return self._child
        command = [sys.executable, "-m", "app.workers.embedhost"]
        command += ["--model", self.model.name, "--directory", str(self._directory)]
        self._child = await asyncio.create_subprocess_exec(
            *limit_argv(_LIMITS, command),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=sandbox_env(),
            start_new_session=True,
        )
        async with asyncio.timeout(_LOAD_S):
            await _ask(self._child, b"", len(_READY))
        log.info("embedding.model_loaded", model=self.model.name)
        return self._child

    async def _stop(self) -> None:
        child, self._child = self._child, None
        if child is None:
            return
        with contextlib.suppress(ProcessLookupError):
            child.send_signal(signal.SIGKILL)
        await child.wait()


async def _ask(child: asyncio.subprocess.Process, line: bytes, size: int) -> bytes:
    if child.stdin is None or child.stdout is None:
        raise EOFError
    child.stdin.write(line)
    await child.stdin.drain()
    return await child.stdout.readexactly(size)


def serve(encoder: Encoder) -> None:
    """The loop of the child: until stdin is closed, which also happens when the worker dies."""
    sys.stdout.buffer.write(_READY)
    sys.stdout.buffer.flush()
    while line := sys.stdin.buffer.readline(_MAX_LINE):
        request = json.loads(line)
        for vector in encoder.encode(request["texts"], question=request["question"]):
            sys.stdout.buffer.write(vector)
        sys.stdout.buffer.flush()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.workers.embedhost")
    parser.add_argument("--model", choices=sorted(MODELS), required=True)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args(argv)
    serve(load(args.model, args.directory))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
