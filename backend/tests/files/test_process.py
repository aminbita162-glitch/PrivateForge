"""file.process tests (C8, D3, D6): what leaves quarantine, and what never does."""

from __future__ import annotations

import io
import json
import os
import uuid
import zipfile
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image

from app.core.clock import FrozenClock
from app.core.crypto.columns import EncryptedJSON, EncryptedText, JSONValue
from app.core.crypto.registry import KeyService
from app.services.files.scan import BlocklistScanner
from app.services.files.store import JOB_EMBED, JOB_PROCESS, FileRecord
from app.services.files.vault import Vault
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.redaction import Analyzer
from app.services.privacy.ruleset import default_ruleset
from app.workers.process import FileProcessor
from app.workers.purge import build_handlers
from app.workers.queue import JobContext, RetryableJobError
from app.workers.sandbox import SandboxLimitError, SandboxResult, SandboxSpec
from tests.core.crypto.fakes import MemoryKeyStore
from tests.files.fakes import MemoryDocumentStore, MemoryFileStore, MemoryJobQueue
from tests.privacy.fakes import inline_redactor

SIZE = (400, 100)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
#: Put together here, so that no scanner takes this file for a leak.
SECRET = "ghp_" + "a1B2c3D4e5F6" * 3
SECRET_BOX = [[120, 40], [380, 40], [380, 60], [120, 60]]


def png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", SIZE, WHITE).save(buffer, format="PNG")
    return buffer.getvalue()


def reading(engine: str, *, confidence: float = 95.0, failed: bool = False) -> dict[str, object]:
    words = [
        {
            "text": "token",
            "polygon": [[10, 40], [80, 40], [80, 60], [10, 60]],
            "confidence": confidence,
            "line": 0,
        },
        {"text": SECRET, "polygon": SECRET_BOX, "confidence": confidence, "line": 0},
    ]
    return {"engine": engine, "view": "original", "failed": failed, "words": words}


@dataclass
class FakeSandbox:
    """Writes what the sandbox process would write; an empty `ok` kind fails."""

    readings: list[dict[str, object]] = field(default_factory=list)
    documents: list[dict[str, object]] = field(default_factory=list)
    broken: str | None = None
    calls: list[str] = field(default_factory=list)

    def __call__(
        self, kind: str, payload: Mapping[str, object], spec: SandboxSpec
    ) -> SandboxResult:
        self.calls.append(kind)
        if kind == self.broken:
            return SandboxResult(ok=False, returncode=-9, killed_by_timeout=True)
        out = Path(str(payload["output"]))
        if kind == "image.decode":
            (out / "pixels.rgb").write_bytes(Image.new("RGB", SIZE, WHITE).tobytes())
            (out / "size.json").write_text(json.dumps({"width": SIZE[0], "height": SIZE[1]}))
        elif kind == "image.ocr":
            engines = sorted({str(row["engine"]) for row in self.readings})
            report = {"engines": engines, "readings": self.readings}
            (out / "reading.json").write_text(json.dumps(report))
        elif kind == "repository":
            (out / "repository.json").write_text(json.dumps(self.documents.pop(0)))
        else:
            (out / "document.json").write_text(json.dumps(self.documents.pop(0)))
        return SandboxResult(ok=True, returncode=0, killed_by_timeout=False)


@dataclass
class World:
    keys: KeyService
    clock: FrozenClock
    vault: Vault
    files: MemoryFileStore = field(default_factory=MemoryFileStore)
    queue: MemoryJobQueue = field(default_factory=MemoryJobQueue)
    documents: MemoryDocumentStore = field(default_factory=MemoryDocumentStore)
    sandbox: FakeSandbox = field(default_factory=FakeSandbox)
    scanner: BlocklistScanner = field(default_factory=BlocklistScanner)
    mime: str = "image/png"
    analyzer: Analyzer = field(default_factory=lambda: PrivacyEngine(default_ruleset()))

    async def upload(self, content: bytes) -> FileRecord:
        file_id = uuid.uuid4()
        key, sha256, size = self.vault.write(file_id, self.keys.active_global(), [content])
        row = FileRecord(
            id=file_id,
            user_id=uuid.uuid4(),
            key_scope="GLOBAL",
            conversation_id=None,
            object_key=key,
            sha256=sha256,
            mime=self.mime,
            size=size,
            original_name_enc=None,
            scan_status="PENDING",
            scan_engine="",
            parse_status="PENDING",
            ocr_text_enc=None,
            derived_from=None,
            created_at=self.clock.now(),
        )
        await self.files.insert_file(row)
        return row

    def context(self, payload: dict[str, JSONValue]) -> JobContext:
        return JobContext(
            job_id=uuid.uuid4(),
            payload=payload,
            files=self.files,
            queue=self.queue,
            keys=self.keys,
            clock=self.clock,
            new_id=uuid.uuid4,
        )

    async def process(self, row: FileRecord, first_page: int | None = None) -> FileRecord:
        handler = FileProcessor(
            vault=self.vault,
            documents=self.documents,
            redactor=inline_redactor(self.analyzer),
            scanner=self.scanner,
            detector=lambda head: self.mime,
            sandbox=self.sandbox,
        )
        await handler(self.context({"file_id": str(row.id), "first_page": first_page}))
        return self.files.rows[row.id]

    def ocr_text(self, row: FileRecord) -> str:
        assert row.ocr_text_enc is not None
        return EncryptedText.open(
            self.keys, table="files", column="ocr_text_enc", row_id=row.id, sealed=row.ocr_text_enc
        )

    def kinds(self) -> list[str]:
        return [job.kind for job in self.queue.jobs.values()]


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()


@pytest.fixture
def world(keys: KeyService, clock: FrozenClock, tmp_path: Path) -> World:
    return World(keys, clock, Vault(tmp_path, keys))


async def test_image_leaves_quarantine_with_the_secret_blacked_out(world: World) -> None:
    world.sandbox.readings = [reading("tesseract"), reading("rapidocr")]
    row = await world.upload(png())
    done = await world.process(row)
    assert (done.scan_status, done.parse_status) == ("CLEAN", "COMPLETED")
    assert done.object_key.startswith("c/")
    assert not world.vault.exists(row.object_key)
    assert SECRET not in world.ocr_text(done)
    assert "token" in world.ocr_text(done)
    (derived,) = await world.files.derived_files(row.id)
    assert (derived.scan_status, derived.mime) == ("CLEAN", "image/png")
    with Image.open(io.BytesIO(world.vault.read_bytes(derived.id, derived.object_key))) as image:
        box = image.convert("RGB").crop((120, 40, 381, 61))
        assert box.getcolors() == [(box.width * box.height, BLACK)]
        assert image.convert("RGB").getpixel((5, 5)) == WHITE
    assert derived.ocr_text_enc is not None
    hidden = EncryptedJSON.open(
        world.keys,
        table="files",
        column="ocr_text_enc",
        row_id=derived.id,
        sealed=derived.ocr_text_enc,
    )
    assert isinstance(hidden, dict)
    assert hidden["hidden"]
    assert SECRET not in json.dumps(hidden)


async def test_a_secret_seen_by_one_engine_only_is_hidden(world: World) -> None:
    blind = reading("tesseract")
    blind["words"] = blind["words"][:1]  # type: ignore[index]
    world.sandbox.readings = [blind, reading("rapidocr")]
    row = await world.upload(png())
    await world.process(row)
    (derived,) = await world.files.derived_files(row.id)
    with Image.open(io.BytesIO(world.vault.read_bytes(derived.id, derived.object_key))) as image:
        assert image.convert("RGB").getpixel((250, 50)) == BLACK


async def test_one_engine_means_text_only(world: World) -> None:
    """OCR-TEXT-ONLY (D4): the text is usable, a sanitized image does not exist."""
    world.sandbox.readings = [reading("tesseract")]
    row = await world.upload(png())
    done = await world.process(row)
    assert done.parse_status == "COMPLETED"
    assert SECRET not in world.ocr_text(done)
    assert await world.files.derived_files(row.id) == []


@pytest.mark.parametrize(
    "bad", [reading("rapidocr", confidence=30.0), reading("rapidocr", failed=True)]
)
async def test_unreliable_image_yields_neither_image_nor_text(
    world: World, bad: dict[str, object]
) -> None:
    world.sandbox.readings = [reading("tesseract"), bad]
    row = await world.upload(png())
    done = await world.process(row)
    assert done.parse_status == "UNRELIABLE"
    assert done.ocr_text_enc is None
    assert await world.files.derived_files(row.id) == []


async def test_infected_file_is_destroyed_before_it_is_parsed(world: World) -> None:
    row = await world.upload(png())
    world.scanner = BlocklistScanner(frozenset({row.sha256.hex()}))
    done = await world.process(row)
    assert (done.scan_status, done.parse_status) == ("INFECTED", "ERROR")
    assert not world.vault.exists(row.object_key)
    assert world.sandbox.calls == []


async def test_killed_sandbox_leaves_the_file_blocked(world: World) -> None:
    world.sandbox.broken = "image.decode"
    row = await world.upload(png())
    with pytest.raises(SandboxLimitError, match="timeout"):
        await world.process(row)
    done = world.files.rows[row.id]
    assert (done.scan_status, done.parse_status) == ("ERROR", "ERROR")
    assert done.object_key == row.object_key


async def test_type_that_changed_since_the_upload_is_refused(world: World) -> None:
    row = await world.upload(png())
    world.files.rows[row.id] = replace(row, mime="image/webp")
    with pytest.raises(ValueError, match="type differs"):
        await world.process(row)
    assert world.files.rows[row.id].scan_status == "ERROR"
    assert world.sandbox.calls == []


class _Down:
    def analyze(self, *_args: object) -> list[object]:
        raise RuntimeError


async def test_redactor_failure_blocks_and_the_repeated_job_finishes(world: World) -> None:
    """CH-6 shape: the job dies after the promotion; its repetition gives one result."""
    world.sandbox.readings = [reading("tesseract"), reading("rapidocr")]
    healthy, world.analyzer = world.analyzer, _Down()  # type: ignore[assignment]
    row = await world.upload(png())
    with pytest.raises(RetryableJobError):
        await world.process(row)
    waiting = world.files.rows[row.id]
    assert waiting.parse_status == "PENDING"
    assert waiting.ocr_text_enc is None
    assert await world.files.derived_files(row.id) == []
    world.analyzer = healthy
    assert (await world.process(row)).parse_status == "COMPLETED"
    await world.process(row)
    assert len(await world.files.derived_files(row.id)) == 1


async def test_file_that_lost_its_job_after_promotion_is_not_pending_for_ever(
    world: World,
) -> None:
    row = await world.upload(png())
    world.files.rows[row.id] = replace(row, scan_status="CLEAN")
    reconcile = build_handlers(world.vault)["vault.reconcile"]
    world.clock.advance(timedelta(minutes=5).total_seconds())
    await reconcile(world.context({}))
    assert world.kinds() == [JOB_PROCESS]
    world.clock.advance(timedelta(hours=1).total_seconds())
    await reconcile(world.context({}))
    assert world.files.rows[row.id].parse_status == "ERROR"


async def test_document_pages_are_stored_once_masked_and_queued(world: World) -> None:
    world.mime = "text/plain"
    world.sandbox.documents = [
        {"chunks": [{"text": f"key {SECRET}", "meta": {"page": 1}}], "next_page": 1, "scans": {}},
        {"chunks": [], "next_page": None, "scans": {"2": [reading("tesseract")]}},
    ]
    row = await world.upload(b"plain text of a document\n")
    first = await world.process(row)
    assert (first.scan_status, first.parse_status) == ("CLEAN", "PENDING")
    assert world.kinds() == [JOB_PROCESS]
    await world.process(row, first_page=0)
    assert world.sandbox.calls == ["document"], "page 0 is stored already"
    done = await world.process(row)
    assert done.parse_status == "COMPLETED"
    assert world.kinds() == [JOB_PROCESS, JOB_EMBED]
    chunks = await world.documents.chunks_of_file(row.id, 10)
    assert [chunk.idx for chunk in chunks] == [0, 1]
    assert [chunk.meta["page"] for chunk in chunks] == [1, 2]
    for chunk in chunks:
        text = EncryptedText.open(
            world.keys,
            table="doc_chunks",
            column="text_enc",
            row_id=chunk.id,
            sealed=chunk.text_enc,
        )
        assert SECRET not in text


# -- repositories ----------------------------------------------------------------


def repository() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        target.writestr("app.py", f"TOKEN = '{SECRET}'")
        target.writestr(".env", SECRET)
    return buffer.getvalue()


async def test_a_repository_becomes_masked_chunks_and_the_archive_is_destroyed(
    world: World,
) -> None:
    world.mime = "application/zip"
    report = {"files": 1, "secret_files": [".env"], "secrets": 1, "links": 0, "skipped": 0}
    world.sandbox.documents = [
        {
            "refused": None,
            "chunks": [
                {"text": "app.py", "meta": {"map": True}},
                {"text": f"File: app.py\nTOKEN = '{SECRET}'", "meta": {"lines": [1, 1]}},
            ],
            "report": report,
        }
    ]
    row = await world.upload(repository())
    done = await world.process(row)
    assert (done.scan_status, done.parse_status) == ("CLEAN", "COMPLETED")
    # The archive holds the .env file: nobody can download it, and its bytes are gone.
    assert done.object_key.startswith("q/")
    assert not world.vault.exists(row.object_key)
    chunks = await world.documents.chunks_of_file(row.id, 10)
    assert [chunk.meta for chunk in chunks] == [{"map": True}, {"lines": [1, 1]}]
    text = EncryptedText.open(
        world.keys,
        table="doc_chunks",
        column="text_enc",
        row_id=chunks[1].id,
        sealed=chunks[1].text_enc,
    )
    assert text.startswith("File: app.py")
    assert SECRET not in text
    assert done.ocr_text_enc is not None
    stored = EncryptedJSON.open(
        world.keys, table="files", column="ocr_text_enc", row_id=row.id, sealed=done.ocr_text_enc
    )
    assert stored == report
    assert world.kinds() == [JOB_EMBED]
    # The worker died before the state was written: the repetition needs no archive.
    world.files.rows[row.id] = replace(done, parse_status="PENDING")
    assert (await world.process(row)).parse_status == "COMPLETED"
    assert len(await world.documents.chunks_of_file(row.id, 10)) == 2


@pytest.mark.parametrize("crash", [False, True])
async def test_a_refused_repository_leaves_only_the_reason(world: World, crash: bool) -> None:
    world.mime = "application/zip"
    world.sandbox.documents = [{"refused": "REPO_UNSAFE_PATH", "chunks": [], "report": {}}]
    world.sandbox.broken = "repository" if crash else None
    row = await world.upload(repository())
    if crash:
        with pytest.raises(SandboxLimitError):
            await world.process(row)
    else:
        await world.process(row)
    done = world.files.rows[row.id]
    assert (done.scan_status, done.parse_status) == ("ERROR", "ERROR")
    assert not world.vault.exists(row.object_key)
    assert await world.documents.chunks_of_file(row.id, 10) == []
    assert (done.ocr_text_enc is None) is crash
