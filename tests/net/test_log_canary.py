"""The log scanner finds a value in every form it may take, and names it without printing it."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from urllib.parse import quote

import log_canary
import pytest

VALUE = "pfcanary 0123/abc@example.org"


@pytest.mark.parametrize(
    "line",
    [
        VALUE,
        quote(VALUE, safe=""),
        VALUE.encode().hex(),
        *(base64.b64encode(b"x" * n + VALUE.encode() + b"tail").decode() for n in range(4)),
    ],
)
def test_every_form_is_found(line: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    values, logs = tmp_path / "values.json", tmp_path / "logs"
    logs.mkdir()
    values.write_text(json.dumps({"title": VALUE}), encoding="utf-8")
    (logs / "a.log").write_text("nothing here\n", encoding="utf-8")
    assert log_canary.main([str(values), str(logs)]) == 0
    (logs / "b.log").write_text(f"before {line} after\n", encoding="utf-8")
    assert log_canary.main([str(values), str(logs)]) == 1
    printed = capsys.readouterr().out
    assert "FOUND b.log: title" in printed
    assert "pfcanary" not in printed


@pytest.mark.parametrize("canaries", [{}, {"title": "short"}])
def test_a_scan_that_proves_nothing_fails(canaries: dict[str, str], tmp_path: Path) -> None:
    values = tmp_path / "values.json"
    values.write_text(json.dumps(canaries), encoding="utf-8")
    assert log_canary.main([str(values), str(tmp_path)]) == 2
