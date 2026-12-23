"""Self-limiting exec bootstrap (C8 sandbox): applies rlimits, then execs.

Usage: python -m app.workers.rlimit --as N --cpu N --nproc N --nofile N -- ARGV...

The limits are applied to this process and inherited by the exec'd body, so
the parent (the worker, possibly threaded) never needs preexec_fn, which is
unsafe in threaded programs. The exec keeps the same process id: the worker
can still kill the job on its wall-clock deadline.
"""

from __future__ import annotations

import argparse
import os
import resource
from typing import Final, NoReturn

_POLICY: Final = {
    "as": resource.RLIMIT_AS,
    "cpu": resource.RLIMIT_CPU,
    "nproc": resource.RLIMIT_NPROC,
    "nofile": resource.RLIMIT_NOFILE,
}


def apply(limits: dict[str, int]) -> None:
    for name, value in limits.items():
        resource.setrlimit(_POLICY[name], (value, value))


def main(argv: list[str] | None = None) -> NoReturn:
    parser = argparse.ArgumentParser(prog="python -m app.workers.rlimit")
    parser.add_argument("--as", dest="address_space", type=int)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--nproc", type=int)
    parser.add_argument("--nofile", type=int)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    limits = {
        name: value
        for name, value in {
            "as": args.address_space,
            "cpu": args.cpu,
            "nproc": args.nproc,
            "nofile": args.nofile,
        }.items()
        if value is not None
    }
    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        parser.error("a command after -- is required")
    apply(limits)
    os.execv(command[0], command)  # noqa: S606 - worker-built argv, never owner input


if __name__ == "__main__":
    main()
