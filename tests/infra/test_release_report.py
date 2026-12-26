"""The gate report and the load verdict say PASS only for what has passed (Phase 17 D3, D6)."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(path: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(Path(path).stem, ROOT / path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check_all = load("scripts/check_all.py")
evaluate = load("tests/load/evaluate.py")
GATES = check_all.read_gates((ROOT / "scripts/gates.txt").read_text(encoding="utf-8"))
WORKFLOW = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
STEPS = check_all.steps_by_job(WORKFLOW)
ROWS = check_all.owner_rows((ROOT / "docs/verify.md").read_text(encoding="utf-8"))


def statuses(results: dict[str, bool], rows: dict[str, str]) -> dict[tuple[str, str], str]:
    return {(g["id"], g["class"]): g["status"] for g in check_all.evaluate(GATES, results, rows)}


def test_every_automated_gate_passes_only_with_all_of_its_steps() -> None:
    results = {step: True for steps in STEPS.values() for step in steps}
    assert {v for (_, kind), v in statuses(results, ROWS).items() if kind == "D"} == {"PASS"}
    for gate in GATES:
        for step in gate.evidence if gate.kind == "D" else ():
            assert statuses({**results, step: False}, ROWS)[gate.id, "D"] == "FAIL"
            missing = {name: value for name, value in results.items() if name != step}
            assert statuses(missing, ROWS)[gate.id, "D"] == "FAIL"


def test_a_gate_of_the_owner_waits_until_every_row_says_pass() -> None:
    waiting = dict.fromkeys(ROWS, "PENDING")
    done = dict.fromkeys(ROWS, "PASS 2027-01-05")
    for gate in GATES:
        if gate.kind == "D":
            continue
        assert statuses({}, waiting)[gate.id, gate.kind] == "PENDING"
        assert statuses({}, done)[gate.id, gate.kind] == "PASS"
        assert statuses({}, {**done, gate.evidence[0]: "PENDING"})[gate.id, gate.kind] == "PENDING"


def test_results_of_the_workflow_and_of_the_local_run() -> None:
    needs = {job: {"result": "success"} for job in STEPS if job != "all-green"}
    needs["net"] = {"result": "failure"}
    found = check_all.read_results(json.dumps(needs), WORKFLOW)
    assert not any(found[step] for step in STEPS["net"])
    assert all(found[step] for step in STEPS["hygiene"])
    assert check_all.read_results("a\tPASS\nb\tFAIL\n", WORKFLOW) == {"a": True, "b": False}


def test_the_report_names_the_commit_and_the_images(tmp_path: Path) -> None:
    results, images, out = tmp_path / "results", tmp_path / "images.json", tmp_path / "out.json"
    steps = [step for steps in STEPS.values() for step in steps]
    results.write_text("".join(f"{step}\tPASS\n" for step in steps), encoding="utf-8")
    image = {"name": "pf-x:local", "digest": "sha256:1", "sbom": "x"}
    images.write_text(json.dumps({"commit": "c1", "images": [image]}), encoding="utf-8")
    files = ["--results", str(results), "--images", str(images), "--out", str(out)]
    assert check_all.main(["--commit", "c1", *files]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["images"] == [{"name": "pf-x:local", "digest": "sha256:1"}]
    assert {gate["commit"] for gate in report["gates"]} == {"c1"}
    assert all(gate["evidence"] for gate in report["gates"])
    assert check_all.main(["--commit", "c2", *files]) == 1, "images of another commit"
    results.write_text("traces\tFAIL\n", encoding="utf-8")
    assert check_all.main(["--commit", "c1", *files]) == 1


def run_of(count: int = 200, **last: int) -> list[dict[str, Any]]:
    """Samples of a flat run; `last` is added to the last quarter of them."""
    flat = {"rss": 700 * 1024 * 1024, "fds": 80, "tasks": 60}
    grown = {name: value + last.get(name, 0) for name, value in flat.items()}
    return [grown if number >= count * 3 // 4 else flat for number in range(count)]


def summary(*, ok: bool = True, count: int = 1800) -> dict[str, Any]:
    overhead = {"med": 20.0, "p(95)": 60.0, "count": count}
    return {
        "metrics": {
            "pf_failures": {"values": {"rate": 0.0}, "thresholds": {"rate<=0.001": {"ok": ok}}},
            "pf_overhead_ms": {"values": overhead, "thresholds": {"p(95)<=150": {"ok": True}}},
        }
    }


@pytest.mark.parametrize(
    ("samples", "result", "problem"),
    [
        (run_of(), summary(), None),
        (run_of(), summary(ok=False), "pf_failures"),
        (run_of(rss=65 * 1024 * 1024), summary(), "rss grows"),
        (run_of(rss=900 * 1024 * 1024), summary(), "memory limit"),
        (run_of(fds=21), summary(), "fds grows"),
        (run_of(tasks=41), summary(), "tasks grows"),
        (run_of(4), summary(), "too few"),
        (run_of(), summary(count=10), "too few"),
    ],
)
def test_the_load_verdict(
    samples: list[dict[str, Any]], result: dict[str, Any], problem: str | None
) -> None:
    line, problems = evaluate.evaluate(samples, result)
    assert not re.search(r"nan", line)
    assert bool(problems) is (problem is not None)
    assert problem is None or any(problem in item for item in problems)
