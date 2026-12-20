"""Coverage thresholds of R-068, evaluated from coverage.py JSON output.

Mode "report" (Phases 2-3) prints the result and never fails; mode "enforce"
(from Phase 4) fails when a threshold is missed. Packages that do not exist yet
are reported as "not present".
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

CRITICAL_PACKAGES = {
    "privacy": "app/services/privacy/",
    "crypto": "app/core/crypto/",
    "router": "app/services/router/",
    "policy": "app/services/policy/",
    "auth": "app/services/auth/",
}
CRITICAL_LINE = 85.0
CRITICAL_BRANCH = 75.0
TOTAL_LINE = 80.0


@dataclass
class Totals:
    statements: int = 0
    covered: int = 0
    branches: int = 0
    covered_branches: int = 0

    def add(self, summary: dict[str, int]) -> None:
        self.statements += summary.get("num_statements", 0)
        self.covered += summary.get("covered_lines", 0)
        self.branches += summary.get("num_branches", 0)
        self.covered_branches += summary.get("covered_branches", 0)

    @property
    def line_pct(self) -> float:
        return 100.0 if self.statements == 0 else 100.0 * self.covered / self.statements

    @property
    def branch_pct(self) -> float:
        return 100.0 if self.branches == 0 else 100.0 * self.covered_branches / self.branches


def evaluate(data: dict[str, object]) -> tuple[list[str], list[str]]:
    files = data.get("files", {})
    if not isinstance(files, dict):
        msg = "coverage JSON has no files mapping"
        raise TypeError(msg)
    lines: list[str] = []
    misses: list[str] = []
    total = Totals()
    for info in files.values():
        total.add(info["summary"])
    lines.append(f"backend total: line {total.line_pct:.1f}% (>= {TOTAL_LINE}%)")
    if total.line_pct < TOTAL_LINE:
        misses.append("backend total line")
    for label, prefix in CRITICAL_PACKAGES.items():
        selected = [info for path, info in files.items() if path.startswith(prefix)]
        if not selected:
            lines.append(f"{label}: not present")
            continue
        package = Totals()
        for info in selected:
            package.add(info["summary"])
        lines.append(
            f"{label}: line {package.line_pct:.1f}% (>= {CRITICAL_LINE}%), "
            f"branch {package.branch_pct:.1f}% (>= {CRITICAL_BRANCH}%)"
        )
        if package.line_pct < CRITICAL_LINE:
            misses.append(f"{label} line")
        if package.branch_pct < CRITICAL_BRANCH:
            misses.append(f"{label} branch")
    return lines, misses


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("report", "enforce"), required=True)
    parser.add_argument("coverage_json", type=Path)
    args = parser.parse_args(argv)
    data = json.loads(args.coverage_json.read_text(encoding="utf-8"))
    lines, misses = evaluate(data)
    for line in lines:
        sys.stdout.write(line + "\n")
    if misses:
        sys.stdout.write(f"below threshold: {', '.join(misses)} (mode {args.mode})\n")
        return 1 if args.mode == "enforce" else 0
    sys.stdout.write(f"coverage thresholds met (mode {args.mode})\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
