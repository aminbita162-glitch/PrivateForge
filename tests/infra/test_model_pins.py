"""Models and language data of the images are the ones pinned in infra/models.lock."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("name", ["en_core_web_md", "tessdata_eng", "tessdata_fas"])
def test_dockerfile_uses_the_locked_model(name: str) -> None:
    rows = [
        line.split()
        for line in (ROOT / "infra/models.lock").read_text(encoding="utf-8").splitlines()
        if line.startswith(f"{name} ")
    ]
    assert len(rows) == 1
    _, url, digest, *_ = rows[0]
    dockerfile = (ROOT / "backend/Dockerfile").read_text(encoding="utf-8")
    assert f"ADD --checksum=sha256:{digest} \\\n    {url} \\\n" in dockerfile
