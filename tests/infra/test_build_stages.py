"""Downloads and builds are separate stages: only the first kind has a network (ADD-13, D5)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILES = sorted([ROOT / "backend/Dockerfile", *(ROOT / "infra").glob("*/Dockerfile")], key=str)
#: Stages that only download. Nothing is started from them and nothing in them is run later.
DOWNLOADS = frozenset({"wheelhouse", "packages"})


def stages(text: str) -> dict[str, tuple[str, list[str]]]:
    """Name to base and RUN instructions, with continued lines joined."""
    found: dict[str, tuple[str, list[str]]] = {}
    current = ""
    for line in text.replace("\\\n", " ").splitlines():
        if start := re.fullmatch(r"FROM (\S+)(?: AS (\S+))?", line):
            current = start[2] or "final"
            found[current] = (start[1], [])
        elif line.startswith("RUN "):
            found[current][1].append(line)
    return found


def test_every_dockerfile_is_known() -> None:
    assert len(DOCKERFILES) == 5


@pytest.mark.parametrize("path", DOCKERFILES, ids=lambda path: path.parent.name)
def test_only_download_stages_have_a_network(path: Path) -> None:
    for name, (base, runs) in stages(path.read_text(encoding="utf-8")).items():
        assert base not in DOWNLOADS, f"{name} is built on a download stage"
        if name not in DOWNLOADS:
            assert all(run.startswith("RUN --network=none ") for run in runs), name
