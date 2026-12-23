"""The language model of the images is the one pinned in infra/models.lock."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_dockerfile_uses_the_locked_model() -> None:
    rows = [
        line.split()
        for line in (ROOT / "infra/models.lock").read_text(encoding="utf-8").splitlines()
        if line.startswith("en_core_web_md ")
    ]
    assert len(rows) == 1
    _, url, digest, *_ = rows[0]
    dockerfile = (ROOT / "backend/Dockerfile").read_text(encoding="utf-8")
    assert f"ADD --checksum=sha256:{digest} \\\n    {url} \\\n" in dockerfile
