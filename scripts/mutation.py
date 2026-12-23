"""Score of a mutmut run over the privacy package (ADD-19), called by scripts/mutation.sh.

Usage: python scripts/mutation.py <mutmut-cicd-stats.json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

THRESHOLD = 60.0
#: Results that prove a test noticed the change.
KILLED = ("killed", "timeout", "segfault")


def score(stats: dict[str, int]) -> float:
    """Return the share of killed mutants in percent; untested mutants count as alive."""
    total = stats["total"] - stats.get("skipped", 0)
    return 100.0 * sum(stats.get(name, 0) for name in KILLED) / total if total else 0.0


def main(path: Path) -> int:
    """Print the score and return 1 below the threshold."""
    stats = json.loads(path.read_text(encoding="utf-8"))
    result = score(stats)
    sys.stdout.write(f"{json.dumps(stats)}\nmutation score: {result:.1f}% (>= {THRESHOLD}%)\n")
    return 0 if result >= THRESHOLD else 1


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
