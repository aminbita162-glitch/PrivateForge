"""Brings lines of ``docker logs --timestamps`` to Loki (Phase 15 D2), standard library only.

scripts/ship_logs.sh starts it once per service in the pinned python image on the internal network
net_observe. The lines are those of stdout, which hold no content (scripts/log_canary.sh). The only
label is the name of the service, so the number of series is that of the services.
Usage: push_logs.py URL SERVICE < lines
"""

from __future__ import annotations

import http.client
import io
import json
import re
import sys
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Final
from urllib.parse import urlsplit

PUSH_PATH: Final = "/loki/api/v1/push"
TIMEOUT_S: Final = 30.0
#: Below the limits of Loki: 256 KB for a line, 4 MB for a request.
MAX_LINE: Final = 200_000
MAX_BATCH_BYTES: Final = 1_000_000
_STAMP: Final = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z (.*)", re.DOTALL)

type Entry = tuple[str, str]


def entry(line: str) -> Entry | None:
    """Time in nanoseconds and text; None for a line without the time of the engine."""
    found = _STAMP.fullmatch(line.rstrip("\r\n"))
    if found is None:
        return None
    second, fraction, text = found.groups()
    moment = datetime.strptime(second, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    return f"{int(moment.timestamp())}{(fraction or '').ljust(9, '0')}", text[:MAX_LINE]


def batches(lines: Iterable[str]) -> Iterator[list[Entry]]:
    batch: list[Entry] = []
    size = 0
    for item in map(entry, lines):
        if item is None or not item[1]:
            continue
        length = len(item[1].encode())
        if batch and size + length > MAX_BATCH_BYTES:
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += length
    if batch:
        yield batch


def push(url: str, service: str, batch: list[Entry]) -> None:
    target = urlsplit(url)
    body = json.dumps({"streams": [{"stream": {"service": service}, "values": batch}]})
    connection = http.client.HTTPConnection(target.netloc, timeout=TIMEOUT_S)
    try:
        connection.request("POST", PUSH_PATH, body.encode(), {"Content-Type": "application/json"})
        status = connection.getresponse().status
    finally:
        connection.close()
    if status != http.client.NO_CONTENT:
        msg = f"Loki answered {status}"
        raise OSError(msg)


def main(arguments: list[str]) -> int:
    url, service = arguments
    lines = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace", newline="\n")
    count = 0
    try:
        for batch in batches(lines):
            push(url, service, batch)
            count += len(batch)
    except OSError as exc:
        sys.stderr.write(f"push_logs: {service}: {exc}\n")
        return 1
    sys.stdout.write(f"{service}: {count} lines\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
