"""Completeness of the documentation (Phase 17 D10, G30), called by scripts/check_docs.sh.

ADR-001 to ADR-027, RB-01 to RB-13 without open ends, every gate of PART E in scripts/gates.txt and
in docs/traceability.md, every step that a gate names in the pipeline, V1 to V14 and every owner row
in docs/verify.md and in docs/OWNER_VERIFICATION.md, every suppression in the register, one version.
The names of the source files come from stdin.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from check_all import ROOT, WORKFLOW, owner_rows, read_gates, steps_by_job

DOCS: Final = ROOT / "docs"
GATES: Final = [f"G{number:02}" for number in range(1, 44)] + [f"GX{n}" for n in range(1, 8)]
OPEN_ENDS: Final = re.compile(r"\b(TODO|TBD|FIXME)\b|Status: skeleton")
BOUNDARY: Final = "FAIL-CLOSED"
SUPPRESSION: Final = re.compile(
    r"# noqa: ([A-Z]+[0-9]+)|# type: ignore\[|eslint-disable|nosemgrep|# nosec"
)


def text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def numbered(directory: str, prefix: str, numbers: range, width: int) -> Iterator[str]:
    for number in numbers:
        name = f"{prefix}-{number:0{width}}"
        found = list((DOCS / directory).glob(f"{name}-*.md"))
        if len(found) != 1:
            yield f"docs/{directory}: {len(found)} files for {name.upper()}"
        elif OPEN_ENDS.search(text_of(found[0])):
            yield f"{found[0].relative_to(ROOT)}: has an open end"


def gates() -> Iterator[str]:
    known = read_gates(text_of(ROOT / "scripts/gates.txt"))
    automated = [gate.id for gate in known if gate.kind == "D"]
    if automated != GATES:
        yield f"scripts/gates.txt: not every gate once: {sorted(set(GATES) ^ set(automated))}"
    traced = text_of(DOCS / "traceability.md")
    yield from (
        f"docs/traceability.md: no row for {name}"
        for name in GATES
        if not re.search(rf"^\| {name} ", traced, re.MULTILINE)
    )
    for gate in known:
        row = re.search(rf"^\| {gate.id} \| .*$", traced, re.MULTILINE)
        cells = row[0].rpartition(" | ")[2] if row else ""
        if f"[{gate.kind}] {' '.join(gate.evidence)}" not in cells:
            yield f"docs/traceability.md: another evidence for {gate.id} [{gate.kind}]"
    steps = {step for job in steps_by_job(text_of(ROOT / WORKFLOW)).values() for step in job}
    rows = owner_rows(text_of(DOCS / "verify.md"))
    for gate in known:
        yield from (
            f"scripts/gates.txt: {gate.id} names {name}, which does not exist"
            for name in gate.evidence
            if name not in (steps if gate.kind == "D" else rows)
        )


def verification() -> Iterator[str]:
    rows = owner_rows(text_of(DOCS / "verify.md"))
    yield from (f"docs/verify.md: no row V{n}" for n in range(1, 15) if f"V{n}" not in rows)
    pack = text_of(DOCS / "OWNER_VERIFICATION.md")
    yield from (
        f"docs/OWNER_VERIFICATION.md: nothing about {name}"
        for name, status in rows.items()
        if status.startswith("PENDING") and not re.search(rf"\b{name}\b", pack)
    )


def suppressions() -> Iterator[str]:
    register = text_of(DOCS / "SUPPRESSIONS.md")
    for name in sys.stdin.read().splitlines():
        if name.startswith("scripts/check_docs"):
            continue
        for line in text_of(ROOT / name).splitlines():
            if (found := SUPPRESSION.search(line)) and name not in register:
                yield f"docs/SUPPRESSIONS.md: no row for {name} ({found[0]})"


def release() -> Iterator[str]:
    version = text_of(ROOT / "VERSION").strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-rc[0-9]+)?", version):
        yield "VERSION: not a version"
    if f"## {version} " not in text_of(ROOT / "CHANGELOG.md"):
        yield f"CHANGELOG.md: no section for {version}"
    if BOUNDARY not in text_of(ROOT / "README.md"):
        yield "README.md: no statement about the data boundary"
    if not text_of(DOCS / "BASELINE.md"):
        yield "docs/BASELINE.md: missing"


def main() -> int:
    problems = [
        *numbered("adr", "adr", range(1, 28), 3),
        *numbered("runbooks", "rb", range(1, 14), 2),
        *gates(),
        *verification(),
        *suppressions(),
        *release(),
    ]
    for problem in problems:
        sys.stderr.write(f"FAIL: {problem}\n")
    if not problems:
        sys.stdout.write("PASS: documentation is complete\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
