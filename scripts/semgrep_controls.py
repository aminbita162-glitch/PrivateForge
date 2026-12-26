"""Positive controls of the rules in infra/semgrep, called by scripts/run_semgrep.sh.

    python semgrep_controls.py write DIR      one file per example of controls.json
    python semgrep_controls.py check RESULT   every rule has found its examples (JSON of semgrep)

An example of a secret has placeholders, so that no file of the repository looks like one:
{A16} are 16 letters and digits, {} is nothing.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Final

RULES: Final = Path(__file__).resolve().parent.parent / "infra/semgrep"


def examples() -> list[dict[str, str]]:
    found: list[dict[str, str]] = json.loads((RULES / "controls.json").read_text(encoding="utf-8"))
    return found


def filled(code: str) -> str:
    code = re.sub(r"\{A([0-9]+)\}", lambda match: ("A7" * 40)[: int(match[1])], code)
    return code.replace("{}", "")


def write(target: Path) -> int:
    for number, item in enumerate(examples()):
        path = target / f"case{number}" / item["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(filled(item["code"]), encoding="utf-8")
    return 0


def check(result: dict[str, Any]) -> int:
    known = set()
    for path in RULES.glob("*.yaml"):
        known |= set(re.findall(r"^  - id: (\S+)$", path.read_text(encoding="utf-8"), re.MULTILINE))
    found = {
        (match["check_id"].rpartition(".")[2], match["path"].partition("case")[2].partition("/")[0])
        for match in result["results"]
    }
    missed = [
        f"{item['rule']} ({item['path']})"
        for number, item in enumerate(examples())
        if (item["rule"], str(number)) not in found
    ]
    missed += [f"{name}: no example" for name in known - {item["rule"] for item in examples()}]
    for line in missed:
        sys.stderr.write(f"FAIL: semgrep control: {line}\n")
    if not missed:
        sys.stdout.write(f"PASS: semgrep controls ({len(known)} rules)\n")
    return 1 if missed else 0


if __name__ == "__main__":
    if sys.argv[1] == "write":
        sys.exit(write(Path(sys.argv[2])))
    sys.exit(check(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))))
