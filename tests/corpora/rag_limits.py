"""The embedding model fits next to the worker into its 1 GB of memory (Phase 13 D1, C8).

rag_eval.py measures the quality without a limit. This check runs in a container with the limits
of the service: the parent holds the language model of the redactor, as the worker does, and the
embedding model runs in its real child process. Without it, a model that is too large would only
show as answers without sources, because the worker goes on when the child is killed.

Usage: python tests/corpora/rag_limits.py MODEL_ROOT [NAME]  (in the worker image, see rag_eval.sh)
"""

from __future__ import annotations

import asyncio
import re
import sys
import time
from pathlib import Path
from typing import Final

from app.core.config import Settings
from app.services.privacy.startup import build_engine
from app.services.rag.embedding import BGE_M3
from app.workers.embedhost import EncoderError, EncoderHost

CGROUP: Final = Path("/sys/fs/cgroup")
#: Longer than the longest input of the model, in both scripts.
LONG: Final = (
    "The boiler valve \u062f\u0631 \u0632\u06cc\u0631\u0632\u0645\u06cc\u0646 is replaced. " * 400
)
ROUNDS: Final = 5


def killed() -> int:
    """Processes of this container that the kernel ended for want of memory."""
    found = re.search(r"^oom_kill (\d+)$", (CGROUP / "memory.events").read_text(), re.MULTILINE)
    return int(found.group(1)) if found else 0


def megabytes(name: str) -> int:
    return int((CGROUP / name).read_text()) // 1_000_000


async def check(root: Path, name: str) -> str | None:
    """None, or why the model cannot run here."""
    engine = build_engine(Settings().redactor_model)
    engine.analyze("My name is Ottilie Nordholm.")
    host = EncoderHost(name, root)
    if not host.available:
        return "no model files"
    try:
        for _ in range(ROUNDS):
            await host.encode([LONG])
            await host.encode(["Who replaces the valve?"], question=True)
    except EncoderError:
        return "the model process ended"
    finally:
        await host.close()
    return "a process was killed for want of memory" if killed() else None


def main(argv: list[str]) -> int:
    start = time.monotonic()
    problem = asyncio.run(check(Path(argv[0]), argv[1] if len(argv) > 1 else BGE_M3.name))
    verdict = "PASS" if problem is None else f"FAIL ({problem})"
    limit = (CGROUP / "memory.max").read_text().strip()
    sys.stdout.write(
        f"rag_limits: {verdict}, {time.monotonic() - start:.1f} s, "
        f"peak {megabytes('memory.peak')} MB with file cache, limit {limit} bytes\n"
    )
    return 1 if problem else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
