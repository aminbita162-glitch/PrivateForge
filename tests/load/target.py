"""The application under load (Phase 17 D3), started by scripts/load.sh in a container of its own.

Real PostgreSQL (scratch database PF_CHAT_TEST_DB), the redactor of production, and a provider
that sends 500 tokens per answer. C6 allows 4 answers at a time in production; this process
allows 20, because the directive wants the platform measured with 20 (KG-053).

Files in the state directory: target.json (port and one session per user) as soon as it is ready,
samples.jsonl (memory, open files, tasks). It ends when a file named "stop" appears.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from collections.abc import AsyncGenerator
from itertools import count
from pathlib import Path
from typing import Final

from app.services.providers.base import DomainEvent, Done, Payload, TextDelta, Usage
from app.services.providers.mock import MockProvider
from chat_env import running_env, serving

STREAMS: Final = 20
TOKENS: Final = 500
#: 50 tokens per second, so one answer takes about ten seconds.
TOKEN_DELAY_S: Final = 0.02
SAMPLE_S: Final = 5.0
PAGE: Final = os.sysconf("SC_PAGE_SIZE")


class TokenProvider(MockProvider):
    """The first token comes at once: the time until then is the overhead of the platform."""

    def __init__(self) -> None:
        super().__init__("test")
        self._answers = count(1)

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        # Real answers differ. With equal ones the redactor would know the text of the next one.
        yield TextDelta(f"answer{next(self._answers)} ")
        for number in range(TOKENS):
            yield TextDelta(f"token{number} ")
            await self._sleep(TOKEN_DELAY_S)
        yield Usage(tokens_in=20, tokens_out=TOKENS)
        yield Done()


def resident_bytes() -> int:
    """Resident memory of every process in this container: the backend and its redactors."""
    total = 0
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                total += int((entry / "statm").read_text(encoding="ascii").split()[1]) * PAGE
            except (FileNotFoundError, ProcessLookupError):
                continue
    return total


async def sample(path: Path, stop: Path) -> None:
    started = time.monotonic()
    with path.open("w", encoding="ascii") as lines:
        while not stop.exists():
            row = {
                "seconds": round(time.monotonic() - started, 1),
                "rss": resident_bytes(),
                "fds": len(list(Path("/proc/self/fd").iterdir())),
                "tasks": len(asyncio.all_tasks()),
            }
            lines.write(json.dumps(row) + "\n")
            lines.flush()
            await asyncio.sleep(SAMPLE_S)


async def main(state: Path) -> None:
    with tempfile.TemporaryDirectory() as directory:
        async with (
            running_env(Path(directory), monthly_usd=100_000, worker_pool=True) as env,
            serving(env.app) as port,
        ):
            env.chat._slots.limit = STREAMS
            env.chat._parts.registry.mock = TokenProvider()
            users = [await env.headers(await env.user(), port) for _ in range(STREAMS)]
            part = state / "target.part"
            part.write_text(json.dumps({"port": port, "users": users}), encoding="utf-8")
            part.rename(state / "target.json")
            await sample(state / "samples.jsonl", state / "stop")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
