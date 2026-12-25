"""E15 reconciliation (DEV-13): Squid CONNECT count for user "backend" vs egress_audit.

Counts successful tunnels in the Squid access log (logformat "pf":
``%ts %>a %un %rm %ru %>Hs %<st``): method CONNECT, user backend, status 200. The log is
a file or a directory with access.log and its rotated parts (Phase 15 D1). The time of a line
is the end of its tunnel; scripts/reconcile.sh chooses bounds at which none was open. The
egress_audit success count between the same bounds is passed in. Exit 0 if equal, 1 on
mismatch, 2 on unreadable input. Reads the log read-only; prints counts only.

With --denied-since it also counts what the gateway refused (alerts, Phase 15 D3).
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

PROXY_USER: Final = "backend"
FIELDS: Final = 7
#: Destination or method not allowed, and missing or wrong credentials.
DENIED: Final = frozenset({"403", "407"})


@dataclass(frozen=True)
class SquidCounts:
    tunnels: int
    other: int
    malformed: int


@dataclass(frozen=True)
class Reconciliation:
    squid_tunnels: int
    audit_successes: int
    malformed: int

    @property
    def matches(self) -> bool:
        return self.squid_tunnels == self.audit_successes


@dataclass(frozen=True)
class Bounds:
    """Seconds since the epoch; the end is not included."""

    since: float = 0.0
    until: float = math.inf

    def hold(self, stamp: str) -> bool:
        """A line without a readable time is kept: it must not hide a tunnel."""
        try:
            moment = float(stamp)
        except ValueError:
            return True
        return self.since <= moment < self.until


def within(lines: Iterable[str], bounds: Bounds) -> list[str]:
    return [line for line in lines if line.strip() and bounds.hold(line.split()[0])]


def count_denied(lines: Iterable[str], since: float) -> int:
    fields = (line.split() for line in within(lines, Bounds(since)))
    return sum(len(item) == FIELDS and item[5] in DENIED for item in fields)


def read_log(path: Path) -> list[str]:
    """Lines of a file, or of access.log and its rotated parts in a directory."""
    files = [path] if path.is_file() else sorted(path.glob("access.log*"))
    return [
        line
        for file in files
        for line in file.read_text(encoding="utf-8", errors="replace").splitlines()
    ]


def count_tunnels(lines: Iterable[str], user: str = PROXY_USER) -> SquidCounts:
    tunnels = other = malformed = 0
    for line in lines:
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != FIELDS:
            malformed += 1
            continue
        _ts, _client, log_user, method, _url, status, _size = fields
        if method == "CONNECT" and log_user == user and status == "200":
            tunnels += 1
        else:
            other += 1
    return SquidCounts(tunnels=tunnels, other=other, malformed=malformed)


def reconcile(lines: Iterable[str], audit_successes: int) -> Reconciliation:
    if audit_successes < 0:
        msg = "audit success count cannot be negative"
        raise ValueError(msg)
    counts = count_tunnels(lines)
    return Reconciliation(
        squid_tunnels=counts.tunnels, audit_successes=audit_successes, malformed=counts.malformed
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reconcile.py")
    parser.add_argument("--squid-log", type=Path, required=True)
    parser.add_argument("--audit-success-count", type=int, required=True)
    parser.add_argument("--since", type=float, default=0.0)
    parser.add_argument("--until", type=float, default=math.inf)
    parser.add_argument("--denied-since", type=float)
    args = parser.parse_args(argv)
    try:
        lines = read_log(args.squid_log)
    except OSError:
        sys.stderr.write("RECONCILE ERROR unreadable squid log\n")
        return 2
    if args.denied_since is not None:
        sys.stdout.write(f"EGRESS denied={count_denied(lines, args.denied_since)}\n")
    try:
        result = reconcile(within(lines, Bounds(args.since, args.until)), args.audit_success_count)
    except ValueError:
        sys.stderr.write("RECONCILE ERROR invalid audit count\n")
        return 2
    verdict = "OK" if result.matches else "MISMATCH"
    sys.stdout.write(
        f"RECONCILE {verdict} squid_tunnels={result.squid_tunnels} "
        f"audit_successes={result.audit_successes} malformed={result.malformed}\n"
    )
    return 0 if result.matches else 1


if __name__ == "__main__":
    raise SystemExit(main())
