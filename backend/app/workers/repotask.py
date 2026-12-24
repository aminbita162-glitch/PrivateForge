"""Sandbox body of a repository import (Phase 13 D6)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

from app.services.files.repository import RepositoryRefusedError, parse

REPOSITORY: Final = "repository.json"


def run(payload: dict[str, object]) -> None:
    """A refused archive is a result, not a crash: the user is told the reason."""
    try:
        found = parse(Path(str(payload["input"])).read_bytes())
        report: dict[str, object] = {
            "refused": None,
            "chunks": [{"text": chunk.text, "meta": chunk.meta} for chunk in found.chunks],
            "report": found.report(),
        }
    except RepositoryRefusedError as exc:
        report = {"refused": exc.code, "chunks": [], "report": {}}
    out = Path(str(payload["output"])) / REPOSITORY
    out.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
