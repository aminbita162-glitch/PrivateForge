"""The canary scanner itself must find planted canaries (guard non-vacuity).

cmd_scan is the engine behind scripts/canary_scan.sh (gate G03/A4): these
tests prove a clean target passes and a planted canary in every form fails.
No database is needed; the scan targets are temporary files.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from canary_run import cmd_scan


def _tokens(path: Path, canary: str) -> Path:
    path.write_text(json.dumps({"canaries": {"message": canary}}), encoding="utf-8")
    return path


def test_scan_passes_clean_targets(tmp_path: Path) -> None:
    tokens = _tokens(tmp_path / "tokens.json", "pfcanary-message-abc123")
    clean = tmp_path / "clean.bin"
    clean.write_bytes(b"completely unrelated bytes" * 100)
    assert cmd_scan(tokens, [clean]) == 0


def test_scan_finds_a_planted_canary_in_every_form(tmp_path: Path) -> None:
    canary = "pfcanary-message-abc123"
    tokens = _tokens(tmp_path / "tokens.json", canary)
    for name, data in {
        "utf8": canary.encode("utf-8"),
        "utf16le": canary.encode("utf-16-le"),
        "utf16be": canary.encode("utf-16-be"),
        "base64": base64.b64encode(canary.encode("utf-8")),
    }.items():
        planted = tmp_path / f"planted-{name}.bin"
        planted.write_bytes(b"padding" + data + b"padding")
        assert cmd_scan(tokens, [planted]) == 1, name


def test_scan_walks_directories(tmp_path: Path) -> None:
    canary = "pfcanary-message-abc123"
    tokens = _tokens(tmp_path / "tokens.json", canary)
    nested = tmp_path / "nested" / "deep"
    nested.mkdir(parents=True)
    (nested / "payload").write_bytes(canary.encode("utf-16-le"))
    assert cmd_scan(tokens, [nested]) == 1
