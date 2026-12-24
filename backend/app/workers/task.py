"""Sandbox task entry (D2): the body of one job, run by app/workers/sandbox.py.

argv: python -m app.workers.task --kind KIND ; the job payload is JSON on stdin. Exit codes:
0 done, 2 unknown kind, anything else a failure (fail-closed: the file becomes ERROR). The
process is disposable: it has no database connection and no key; it reads and writes only
the files named in the payload.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from typing import Final

#: Kind -> function; a module is imported only for its own kind.
TASKS: Final = {
    "image.decode": ("app.workers.imagetask", "run_decode"),
    "image.ocr": ("app.workers.imagetask", "run_ocr"),
    "document": ("app.workers.doctask", "run"),
    "repository": ("app.workers.repotask", "run"),
}
_EXIT_UNKNOWN_KIND: Final = 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.workers.task")
    parser.add_argument("--kind", required=True)
    args = parser.parse_args(argv)
    payload = json.loads(sys.stdin.read())
    target = TASKS.get(args.kind)
    if target is None or not isinstance(payload, dict):
        return _EXIT_UNKNOWN_KIND
    module, function = target
    getattr(importlib.import_module(module), function)(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
