"""A worker process that hangs in OCR until it is killed (CH-6, see test_files_sql.py)."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from PIL import Image
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import SystemClock
from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.core.crypto.unlock import KeyManager
from app.db.engine import create_db_engine
from app.db.filestore import SqlDocumentStore, SqlFileStore, SqlJobQueue
from app.db.keystore import SqlKeyStore
from app.db.uuid7 import new_id
from app.services.files.scan import BlocklistScanner
from app.services.files.store import JOB_PROCESS, DocumentStore
from app.services.files.vault import Vault
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.redaction import Redactor
from app.services.privacy.ruleset import default_ruleset
from app.workers.process import FileProcessor, Sandbox
from app.workers.queue import WorkerLoop
from app.workers.sandbox import SandboxResult, SandboxSpec

MARKER = "ocr-started"
SIZE = (400, 100)
_WORD = {
    "text": "invoice",
    "polygon": [[10, 40], [80, 40], [80, 60], [10, 60]],
    "confidence": 95.0,
    "line": 0,
}


def stand_in(kind: str, payload: Mapping[str, object], spec: SandboxSpec) -> SandboxResult:
    """Writes what the parser process writes for a white picture or a short document."""
    out = Path(str(payload["output"]))
    if kind == "image.decode":
        (out / "pixels.rgb").write_bytes(Image.new("RGB", SIZE, (255, 255, 255)).tobytes())
        (out / "size.json").write_text(json.dumps({"width": SIZE[0], "height": SIZE[1]}))
    elif kind == "image.ocr":
        readings = [
            {"engine": engine, "view": "original", "failed": False, "words": [_WORD]}
            for engine in ("rapidocr", "tesseract")
        ]
        report = {"engines": ["rapidocr", "tesseract"], "readings": readings}
        (out / "reading.json").write_text(json.dumps(report))
    else:
        chunks = [{"text": "synthetic page", "meta": {"page": 1}}]
        report = {"chunks": chunks, "next_page": None, "scans": {}}
        (out / "document.json").write_text(json.dumps(report))
    return SandboxResult(ok=True, returncode=0, killed_by_timeout=False)


def processor(
    engine: AsyncEngine,
    vault: Vault,
    detector: Callable[[bytes], str],
    sandbox: Sandbox = stand_in,
    documents: DocumentStore | None = None,
) -> FileProcessor:
    return FileProcessor(
        vault=vault,
        documents=documents or SqlDocumentStore(engine),
        redactor=Redactor(PrivacyEngine(default_ruleset()), b"p" * 32),
        scanner=BlocklistScanner(),
        detector=detector,
        sandbox=sandbox,
    )


async def main(root: Path, marker: Path) -> None:
    settings = Settings()
    engine = create_db_engine(settings)
    keys = KeyService(SqlKeyStore(engine))
    assert await KeyManager(keys, settings).unlock_from_keyfile()

    def hanging(kind: str, payload: Mapping[str, object], spec: SandboxSpec) -> SandboxResult:
        if kind == "image.ocr":
            marker.touch()
            time.sleep(600)
        return stand_in(kind, payload, spec)

    loop = WorkerLoop(
        queue=SqlJobQueue(engine),
        files=SqlFileStore(engine),
        keys=keys,
        clock=SystemClock(),
        sleep=asyncio.sleep,
        handlers={
            JOB_PROCESS: processor(engine, Vault(root, keys), lambda _: "image/png", hanging)
        },
        new_id=new_id,
        worker_name="doomed-worker",
    )
    await loop.run(asyncio.Event())


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), Path(sys.argv[2])))
