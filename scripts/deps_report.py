"""Licenses and newer releases of the locked packages, called by scripts/deps_report.sh.

Usage: python deps_report.py DIR   (python.json and npm.json with newer releases, when they exist)
Python packages are read from the environment of the tests, npm packages from the lock file.
"""

from __future__ import annotations

import json
import re
import sys
from importlib import metadata
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parent.parent
#: R-071, with the names that package metadata uses for the same licenses.
ALLOWED: Final = re.compile(
    r"\b(MIT|MIT-0|MIT-CMU|0BSD|BSD|Apache|ISC|ISCL|MPL-2\.0|MPL 2\.0|Mozilla Public License 2\.0"
    r"|PSF|Python Software Foundation|Python-2\.0|Unlicense|CC0-1\.0|BlueOak-1\.0\.0)\b",
    re.IGNORECASE,
)
#: Never without an explanation, also as one license of several.
COPYLEFT: Final = re.compile(r"GPL|General Public", re.IGNORECASE)


def python_packages() -> list[tuple[str, str, str]]:
    found = []
    for package in metadata.distributions():
        about = package.metadata
        license_name = about.get("License-Expression") or "; ".join(
            item.rpartition("::")[2].strip()
            for item in about.get_all("Classifier") or []
            if item.startswith("License ::")
        )
        first_line = (about.get("License") or "").partition("\n")[0]
        found.append((about["Name"], package.version, license_name or first_line or "unknown"))
    return sorted(found, key=lambda item: item[0].lower())


def npm_packages() -> list[tuple[str, str, str]]:
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text(encoding="utf-8"))
    return sorted(
        {
            (
                path.rpartition("node_modules/")[2],
                item["version"],
                str(item.get("license", "unknown")),
            )
            for path, item in lock["packages"].items()
            if path
        }
    )


def newer(path: Path) -> list[str]:
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        return []
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [f"{row['name']} {row['version']} -> {row['latest_version']}" for row in data]
    return [f"{name} {row.get('current', '-')} -> {row['latest']}" for name, row in data.items()]


def main(directory: Path) -> int:
    explained = (ROOT / "docs/DEPENDENCIES.md").read_text(encoding="utf-8").lower()
    lines, problems = ["# Dependency report", ""], []
    for title, packages in (("Python", python_packages()), ("npm", npm_packages())):
        lines += [f"## {title} ({len(packages)})", "", "| Name | Version | License |"]
        lines.append("| --- | --- | --- |")
        for name, version, license_name in packages:
            lines.append(f"| {name} | {version} | {license_name} |")
            fine = ALLOWED.search(license_name) and not COPYLEFT.search(license_name)
            if not fine and name.lower() not in explained:
                problems.append(f"{title}: {name} {version}: {license_name}")
        lines.append("")
    releases = newer(directory / "python.json") + newer(directory / "npm.json")
    lines += [f"## Newer releases ({len(releases)})", "", *(f"- {item}" for item in releases), ""]
    (directory / "report.md").write_text("\n".join(lines), encoding="utf-8")
    sys.stdout.write("\n".join(lines[-len(releases) - 3 :]) + "\n")
    for item in problems:
        sys.stderr.write(f"FAIL: license is not covered by R-071 or docs/DEPENDENCIES.md: {item}\n")
    if not problems:
        sys.stdout.write("PASS: licenses\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
