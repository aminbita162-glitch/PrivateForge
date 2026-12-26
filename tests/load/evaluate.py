"""Verdict of a load or soak run (Phase 17 D3), called by scripts/load.sh.

Usage: python evaluate.py <state directory>. Bounds of errors and overhead are thresholds of the
k6 script; this adds memory (limit and growth), open files and tasks, and prints one line.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import median
from typing import Any, Final

MAX_RSS: Final = 1536 * 1024 * 1024
#: The last quarter of the run may lie this much above the second one.
MAX_RSS_GROWTH: Final = 64 * 1024 * 1024
MAX_FD_GROWTH: Final = 20
MAX_TASK_GROWTH: Final = 40
MIN_SAMPLES: Final = 12
MIN_ANSWERS: Final = 100


def growth(samples: list[dict[str, Any]], name: str) -> float:
    """Median of the last quarter minus the median of the second one; the first is warm-up."""
    quarter = len(samples) // 4
    values = [float(item[name]) for item in samples]
    return median(values[-quarter:]) - median(values[quarter : 2 * quarter])


def evaluate(samples: list[dict[str, Any]], summary: dict[str, Any]) -> tuple[str, list[str]]:
    """The line for the report and what is wrong."""
    metrics = summary["metrics"]
    failures, overhead = metrics["pf_failures"]["values"], metrics["pf_overhead_ms"]["values"]
    problems = [
        f"{name} {rule}"
        for name, metric in metrics.items()
        for rule, result in metric.get("thresholds", {}).items()
        if not result["ok"]
    ]
    if len(samples) < MIN_SAMPLES or overhead["count"] < MIN_ANSWERS:
        return "too short to say anything", [*problems, "too few samples or answers"]
    peak = max(int(item["rss"]) for item in samples)
    grown = {name: growth(samples, name) for name in ("rss", "fds", "tasks")}
    if peak >= MAX_RSS:
        problems.append("memory limit")
    limits = {"rss": MAX_RSS_GROWTH, "fds": MAX_FD_GROWTH, "tasks": MAX_TASK_GROWTH}
    problems += [f"{name} grows" for name, limit in limits.items() if grown[name] > limit]
    mib = 1024 * 1024
    line = (
        f"answers={overhead['count']} errors={100 * failures['rate']:.3f}%"
        f" overhead p50={overhead['med']:.1f} ms p95={overhead['p(95)']:.1f} ms"
        f" rss peak={peak / mib:.0f} MiB growth={grown['rss'] / mib:+.1f} MiB"
        f" fds growth={grown['fds']:+.0f} tasks growth={grown['tasks']:+.0f}"
    )
    return line, problems


def main(state: Path) -> int:
    lines = (state / "samples.jsonl").read_text(encoding="ascii").splitlines()
    summary = json.loads((state / "summary.json").read_text(encoding="utf-8"))
    line, problems = evaluate([json.loads(item) for item in lines], summary)
    verdict = "FAIL (" + ", ".join(problems) + ")" if problems else "PASS"
    sys.stdout.write(f"load: {line}: {verdict}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
