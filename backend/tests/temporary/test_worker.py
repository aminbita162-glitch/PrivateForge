"""The way of a file to the worker and back (Phase 13 D7), with the real file handler."""

from __future__ import annotations

import asyncio
import json
import tempfile
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from app.core.clock import FrozenClock
from app.services.files.scan import BlocklistScanner
from app.services.files.store import DocumentStore
from app.services.files.vault import Vault
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.ruleset import default_ruleset
from app.services.temporary.files import MAX_BYTES
from app.services.temporary.worker import Processed, SocketFileWorker
from app.workers.embed import one_at_a_time
from app.workers.process import FileProcessor
from app.workers.queue import Handler, JobContext, RetryableJobError
from app.workers.sandbox import SandboxResult, SandboxSpec
from app.workers.tempfiles import FileServer
from tests.files.test_process import SECRET, FakeSandbox, png, reading
from tests.privacy.fakes import inline_redactor


@dataclass
class Bench:
    path: Path
    clock: FrozenClock
    mime: str = "text/plain"
    sandbox: FakeSandbox = field(default_factory=FakeSandbox)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    started: list[uuid.UUID] = field(default_factory=list)
    error: Exception | None = None

    def handler(self, vault: Vault, documents: DocumentStore) -> Handler:
        process = FileProcessor(
            vault=vault,
            documents=documents,
            redactor=inline_redactor(PrivacyEngine(default_ruleset())),
            scanner=BlocklistScanner(),
            detector=lambda _: self.mime,
            sandbox=self._sandbox,
        )

        async def run(context: JobContext) -> None:
            if self.error is not None:
                raise self.error
            if await context.files.file(uuid.UUID(str(context.payload["file_id"]))) is not None:
                self.started.append(context.job_id)
            await process(context)

        return one_at_a_time(self.lock, run)

    def _sandbox(
        self, kind: str, payload: Mapping[str, object], spec: SandboxSpec
    ) -> SandboxResult:
        return self.sandbox(kind, payload, spec)

    async def send(self, content: bytes) -> Processed:
        return await SocketFileWorker(self.path).process("plan.txt", self.mime, content)


@pytest.fixture
async def bench(
    clock: FrozenClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Bench]:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    found = Bench(tmp_path / "files.sock", clock)
    server = FileServer(found.path, found.handler, clock, uuid.uuid4)
    await server.start()
    assert found.path.stat().st_mode & 0o777 == 0o660
    yield found
    await server.stop()
    # Whatever happened: the worker keeps nothing.
    assert list(work.iterdir()) == []


async def test_a_document_comes_back_masked_with_every_page(bench: Bench) -> None:
    text = f"token {SECRET}"
    pages = [
        ([{"text": text, "meta": {"page": 1}}], 1),
        ([{"text": "b", "meta": {"page": 2}}], None),
    ]
    bench.sandbox.documents = [
        {"chunks": chunks, "scans": {}, "next_page": page} for chunks, page in pages
    ]
    found = await bench.send(b"a document")
    assert (found.scan_status, found.parse_status) == ("CLEAN", "COMPLETED")
    assert [meta for _, meta in found.chunks] == [{"page": 1}, {"page": 2}]
    assert SECRET not in found.chunks[0][0]
    assert len(bench.started) == 2


async def test_a_picture_comes_back_with_its_sanitized_copy(bench: Bench) -> None:
    bench.mime = "image/png"
    bench.sandbox.readings = [reading("tesseract"), reading("rapidocr")]
    found = await bench.send(png())
    assert (found.scan_status, found.parse_status) == ("CLEAN", "COMPLETED")
    assert found.image.startswith(b"\x89PNG")
    assert found.hidden
    assert found.ocr_text is not None
    assert SECRET not in found.ocr_text


@pytest.mark.parametrize("error", [RetryableJobError(), ValueError("x")])
async def test_a_failure_blocks_the_file(bench: Bench, error: Exception) -> None:
    bench.error = error
    found = await bench.send(b"text")
    assert (found.scan_status, found.parse_status, found.chunks) == ("ERROR", "ERROR", [])


async def test_a_file_whose_chat_has_ended_is_not_opened(bench: Bench) -> None:
    async with bench.lock:
        sending = asyncio.create_task(bench.send(b"text"))
        await asyncio.sleep(0.05)
        sending.cancel()
        await asyncio.gather(sending, return_exceptions=True)
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.05)
    assert bench.started == []


@pytest.mark.parametrize("size", [0, -1, MAX_BYTES + 1, "x", None])
async def test_a_bad_request_gets_no_answer(bench: Bench, size: object) -> None:
    reader, writer = await asyncio.open_unix_connection(bench.path)
    head = {"name": "a", "mime": "text/plain", "size": size}
    writer.write(json.dumps(head).encode() + b"\n")
    assert await reader.read() == b""
    writer.close()
