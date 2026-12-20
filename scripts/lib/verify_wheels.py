"""R-052a wheel availability check for hashed lockfiles (run by scripts/verify_wheels.sh).

For every locked package whose markers apply to Linux CPython 3.12, at least one
wheel whose sha256 is in the lock must be installable on manylinux x86_64 and on
manylinux aarch64 (glibc <= 2.39), or be a pure-Python wheel. Metadata comes
from the PyPI JSON API; nothing is installed.
"""

from __future__ import annotations

import http.client
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from packaging.markers import Marker
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

ARCHES = ("x86_64", "aarch64")
MAX_GLIBC_MINOR = 39
PYPI_HOST = "pypi.org"
PYPI_PATH = "/pypi/{name}/{version}/json"
_REQ = re.compile(
    r"^(?P<name>[A-Za-z0-9._-]+)==(?P<version>[^\s;\\]+)"
    r"\s*(?:;\s*(?P<marker>[^\\]+?))?\s*\\?$"
)
_HASH = re.compile(r"--hash=sha256:(?P<digest>[0-9a-f]{64})")


@dataclass
class Locked:
    name: str
    version: str
    marker: str | None
    hashes: set[str] = field(default_factory=set)


def parse_lock(path: Path) -> list[Locked]:
    entries: list[Locked] = []
    current: Locked | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _REQ.match(line)
        if match:
            marker = match.group("marker")
            current = Locked(match.group("name"), match.group("version"), marker)
            entries.append(current)
        for digest in _HASH.finditer(line):
            if current is None:
                msg = f"{path}: hash before requirement"
                raise ValueError(msg)
            current.hashes.add(digest.group("digest"))
    return entries


def supported_tags(arch: str) -> set[Tag]:
    platforms = [f"manylinux_2_{minor}_{arch}" for minor in range(MAX_GLIBC_MINOR, 4, -1)]
    platforms.append(f"manylinux2014_{arch}")
    if arch == "x86_64":
        platforms += ["manylinux2010_x86_64", "manylinux1_x86_64"]
    tags = set(cpython_tags(python_version=(3, 12), abis=["cp312"], platforms=platforms))
    tags |= set(compatible_tags(python_version=(3, 12), interpreter="cp312", platforms=platforms))
    return tags


def marker_applies(marker: str | None, arch: str) -> bool:
    if marker is None:
        return True
    env = {
        "implementation_name": "cpython",
        "platform_python_implementation": "CPython",
        "platform_machine": arch,
        "platform_system": "Linux",
        "sys_platform": "linux",
        "os_name": "posix",
        "python_version": "3.12",
        "python_full_version": "3.12.16",
    }
    return Marker(marker).evaluate(env)


def wheel_files(entry: Locked) -> list[tuple[str, str]]:
    path = PYPI_PATH.format(name=canonicalize_name(entry.name), version=entry.version)
    connection = http.client.HTTPSConnection(PYPI_HOST, timeout=30)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != http.HTTPStatus.OK:
            msg = f"PyPI returned HTTP {response.status} for {entry.name}=={entry.version}"
            raise RuntimeError(msg)
        data = json.loads(response.read())
    finally:
        connection.close()
    return [
        (item["filename"], item["digests"]["sha256"])
        for item in data["urls"]
        if item["packagetype"] == "bdist_wheel"
    ]


def main(paths: list[str]) -> int:
    tag_sets = {arch: supported_tags(arch) for arch in ARCHES}
    seen: dict[tuple[str, str], Locked] = {}
    for path in paths:
        for entry in parse_lock(Path(path)):
            key = (canonicalize_name(entry.name), entry.version)
            if key in seen:
                seen[key].hashes |= entry.hashes
            else:
                seen[key] = entry
    failures: list[str] = []
    for (name, version), entry in sorted(seen.items()):
        arches = [arch for arch in ARCHES if marker_applies(entry.marker, arch)]
        if not arches:
            sys.stdout.write(f"skip  {name}=={version} (marker excludes linux)\n")
            continue
        files = [(fn, digest) for fn, digest in wheel_files(entry) if digest in entry.hashes]
        missing = []
        for arch in arches:
            ok = any(
                tag in tag_sets[arch] for fn, _ in files for tag in parse_wheel_filename(fn)[3]
            )
            if not ok:
                missing.append(arch)
        if missing:
            failures.append(f"{name}=={version}: no locked wheel for {', '.join(missing)}")
        else:
            sys.stdout.write(f"ok    {name}=={version}\n")
    for failure in failures:
        sys.stderr.write(f"FAIL  {failure}\n")
    if failures:
        return 1
    sys.stdout.write(f"PASS: wheels available for {len(seen)} locked packages\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
