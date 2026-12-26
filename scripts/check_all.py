"""Report of every gate in PART E (Phase 17 D6), called by scripts/check_all.sh.

Reads scripts/gates.txt, the results of the pipeline steps and docs/verify.md, and writes one
record per gate and class: id, class, title, status, evidence, commit. A gate of class D is PASS
only when every step it names has passed; a step without a result makes it FAIL. L and M are
PENDING until the owner has recorded PASS in docs/verify.md.

    python check_all.py --commit SHA --results FILE --images FILE --out FILE
    --results  lines "<step>\t<PASS|FAIL>" of ci_local.sh, or the JSON of "needs" from the workflow
    --images   release/images.json, when there is one
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parent.parent
CLASSES: Final = frozenset({"D", "L", "M"})
WORKFLOW: Final = ".github/workflows/ci.yml"
#: Column of the tables in docs/verify.md, counted from 0.
STATUS: Final = 3


@dataclass(frozen=True)
class Gate:
    id: str
    kind: str
    title: str
    evidence: tuple[str, ...]


def read_gates(text: str) -> list[Gate]:
    gates = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        name, kind, title, evidence = (part.strip() for part in line.split("|"))
        if kind not in CLASSES or not evidence:
            raise ValueError(line)
        gates.append(Gate(name, kind, title, tuple(evidence.split())))
    return gates


def steps_by_job(workflow: str) -> dict[str, list[str]]:
    """The parity ids of every job of the workflow, in order."""
    jobs: dict[str, list[str]] = {}
    current = ""
    for line in workflow.partition("\njobs:\n")[2].splitlines():
        if job := re.fullmatch(r"  ([a-z0-9-]+):", line):
            current = job[1]
            jobs[current] = []
        elif step := re.search(r"# parity:([a-z0-9-]+)$", line):
            jobs[current].append(step[1])
    return jobs


def read_results(text: str, workflow: str) -> dict[str, bool]:
    """Step to passed. In CI a job is green only when each of its steps is."""
    if not text.lstrip().startswith("{"):
        rows = (line.split("\t") for line in text.splitlines() if line)
        return {step: result == "PASS" for step, result in rows}
    needs = json.loads(text)
    return {
        step: needs[job]["result"] == "success"
        for job, steps in steps_by_job(workflow).items()
        if job in needs
        for step in steps
    }


def owner_rows(verify: str) -> dict[str, str]:
    """Id to status of the tables of docs/verify.md (columns: id, item, phase, status, text)."""
    rows = {}
    for line in verify.splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if re.fullmatch(r"(V|L-|M-|V-A)[0-9]+", cells[0]) and len(cells) > STATUS:
            rows[cells[0]] = cells[STATUS]
    return rows


def evaluate(gates: Sequence[Gate], results: dict[str, bool], rows: dict[str, str]) -> list[Any]:
    found = []
    for gate in gates:
        if gate.kind == "D":
            passed = all(results.get(step, False) for step in gate.evidence)
            status = "PASS" if passed else "FAIL"
            evidence = [f"{WORKFLOW}#{step}" for step in gate.evidence]
        else:
            passed = all(rows[name].startswith("PASS") for name in gate.evidence)
            status = "PASS" if passed else "PENDING"
            evidence = [f"docs/verify.md#{name}" for name in gate.evidence]
        record = {"id": gate.id, "class": gate.kind, "title": gate.title, "status": status}
        found.append({**record, "evidence": evidence})
    return found


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="report of every gate")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--images", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    workflow = (ROOT / WORKFLOW).read_text(encoding="utf-8")
    gates = evaluate(
        read_gates((ROOT / "scripts/gates.txt").read_text(encoding="utf-8")),
        read_results(args.results.read_text(encoding="utf-8"), workflow),
        owner_rows((ROOT / "docs/verify.md").read_text(encoding="utf-8")),
    )
    images = []
    if args.images is not None and args.images.exists():
        manifest = json.loads(args.images.read_text(encoding="utf-8"))
        if manifest["commit"] != args.commit:
            sys.stderr.write("check_all: images.json belongs to another commit\n")
            return 1
        images = [{"name": item["name"], "digest": item["digest"]} for item in manifest["images"]]
    report = {
        "commit": args.commit,
        "images": images,
        "gates": [{**gate, "commit": args.commit} for gate in gates],
    }
    args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    for gate in gates:
        sys.stdout.write(f"{gate['status']:<8}{gate['id']:<4} [{gate['class']}] {gate['title']}\n")
    failed = [gate["id"] for gate in gates if gate["status"] == "FAIL"]
    pending = sum(gate["status"] == "PENDING" for gate in gates)
    verdict = f"FAIL ({', '.join(failed)})" if failed else "PASS"
    sys.stdout.write(f"check_all: automated gates {verdict}, {pending} wait for the owner\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
