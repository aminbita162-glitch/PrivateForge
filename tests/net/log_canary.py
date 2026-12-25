"""Looks for the values of the e2e suite in logs (Phase 15 D1/D7, A6, G25); standard library only.

Run by scripts/log_canary.sh. A value is searched as text, percent-encoded, in hex and in base64
at every alignment. Only the names of found values are printed, never the values.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from urllib.parse import quote

#: Shorter values would be found by accident.
MIN_LENGTH = 12


def _say(line: str) -> None:
    sys.stdout.write(f"log canary: {line}\n")


def forms(value: str) -> set[bytes]:
    raw = value.encode()
    found = {raw, quote(value, safe="").encode(), raw.hex().encode()}
    for shift in range(3):
        # Characters that depend on the neighbours of the value are left out.
        encoded = base64.b64encode(b"\0" * shift + raw)
        found.add(encoded[(shift * 8 + 5) // 6 : (shift + len(raw)) * 8 // 6])
    return found


def scan(canaries: dict[str, str], logs: list[Path]) -> list[str]:
    hits: list[str] = []
    for path in logs:
        content = path.read_bytes()
        hits += [
            f"{path.name}: {name}"
            for name, value in canaries.items()
            if any(form in content for form in forms(value))
        ]
    return hits


def main(argv: list[str]) -> int:
    canaries: dict[str, str] = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    logs = sorted(path for path in Path(argv[1]).rglob("*") if path.is_file())
    short = [name for name, value in canaries.items() if len(value) < MIN_LENGTH]
    empty = [path.name for path in logs if path.stat().st_size == 0]
    if not canaries or short:
        _say(f"FAIL (no values, or too short to search: {short})")
        return 2
    hits = scan(canaries, logs)
    for hit in hits:
        _say(f"FOUND {hit}")
    _say(f"{len(canaries)} values, {len(logs)} logs ({len(empty)} empty)")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
