"""Sandbox body of a document job (C8): parse, chunk and read scanned pages."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Final

from PIL import Image

from app.services.files.documents import PageReader, parse
from app.workers.imagetask import read_page

DOCUMENT: Final = "document.json"
#: No new page is started after this time, so that a job ends before its limit of 180 s.
OCR_BUDGET_S: Final = 110.0


def run(payload: dict[str, object]) -> None:
    """Entry point of the task kind `file.process.document`."""
    deadline = time.monotonic() + OCR_BUDGET_S

    def read(page: Image.Image) -> object:
        return read_page(page)

    parsed = parse(
        Path(str(payload["input"])).read_bytes(),
        str(payload["mime"]),
        str(payload["suffix"]),
        int(str(payload["first_page"])),
        PageReader(read, lambda: time.monotonic() < deadline),
    )
    report = {
        "chunks": [{"text": chunk.text, "meta": chunk.meta} for chunk in parsed.chunks],
        "next_page": parsed.next_page,
        "scans": {str(page): readings for page, readings in parsed.scans.items()},
    }
    out = Path(str(payload["output"])) / DOCUMENT
    out.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
