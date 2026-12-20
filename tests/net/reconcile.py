"""E15 reconciliation (DEV-13): Squid CONNECT count for user "backend" vs egress_audit.

Counts successful tunnels in the Squid access log (logformat "pf":
``%ts %>a %un %rm %ru %>Hs %<st``): method CONNECT, user backend, status 200.
The egress_audit success count is passed in (the table is created in Phase 4 and
written from Phase 10; until then it is 0). Exit 0 if equal, 1 on mismatch,
2 on unreadable input. Reads the log read-only; prints counts only.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

PROXY_USER: Final = "backend"
FIELDS: Final = 7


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
    args = parser.parse_args(argv)
    try:
        text = args.squid_log.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        text = ""
    except OSError:
        sys.stderr.write("RECONCILE ERROR unreadable squid log\n")
        return 2
    try:
        result = reconcile(text.splitlines(), args.audit_success_count)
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
