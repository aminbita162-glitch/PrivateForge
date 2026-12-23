"""Platform overhead: time from the request to the first token with the mock provider (S2, A1).

Runs the application behind uvicorn on loopback with a real PostgreSQL. Bounds:
- default (CI): warm p95 <= 600 ms, cold <= 3000 ms. Shared runners are slow and noisy; these
  bounds only catch gross regressions.
- PF_BENCH_STRICT=1 ([M] / nightly on the target host): warm p95 <= 150 ms, cold <= 800 ms (B10 S2).

Usage, with the stack up (scripts/net.sh up): [PF_BENCH_STRICT=1] scripts/net.sh db
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx

from app.db.uuid7 import new_id
from chat_env import running_env, serving

CI_BOUNDS_MS = (600.0, 3000.0)
STRICT_BOUNDS_MS = (150.0, 800.0)
#: Below the limit of 30 messages per minute and user.
PER_USER = 25
USERS = 4


def percentile(values: list[float], percent: int) -> float:
    """Nearest-rank percentile."""
    rank = -(-len(values) * percent // 100)
    return sorted(values)[rank - 1]


async def first_token_ms(client: httpx.AsyncClient, conversation: str) -> float:
    started = time.perf_counter()
    first = 0.0
    async with client.stream(
        "POST",
        f"/conversations/{conversation}/messages",
        json={"content": f"synthetic question {new_id()}"},
        headers={"Idempotency-Key": f"bench-{new_id()}"},
    ) as reply:
        reply.raise_for_status()
        async for line in reply.aiter_lines():
            if not first and line == "event: token":
                first = (time.perf_counter() - started) * 1000
    if not first:
        msg = "the stream had no token"
        raise RuntimeError(msg)
    return first


async def measure() -> tuple[float, list[float]]:
    """(cold, warm samples) in ms."""
    samples: list[float] = []
    with tempfile.TemporaryDirectory() as directory:
        async with (
            running_env(Path(directory), monthly_usd=100_000, worker_pool=True) as env,
            serving(env.app) as port,
        ):
            for _ in range(USERS):
                headers = await env.headers(await env.user(), port)
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{port}/api/v1", headers=headers, trust_env=False
                ) as client:
                    created = await client.post("/conversations", json={})
                    created.raise_for_status()
                    for _ in range(PER_USER):
                        samples.append(await first_token_ms(client, created.json()["id"]))
    return samples[0], samples[1:]


def main() -> int:
    strict = os.environ.get("PF_BENCH_STRICT") == "1"
    warm_bound, cold_bound = STRICT_BOUNDS_MS if strict else CI_BOUNDS_MS
    cold, warm = asyncio.run(measure())
    p50, p95 = percentile(warm, 50), percentile(warm, 95)
    ok = p95 <= warm_bound and cold <= cold_bound
    sys.stdout.write(
        f"overhead_bench: warm n={len(warm)} p50={p50:.1f} ms p95={p95:.1f} ms"
        f" (<= {warm_bound:.0f}), cold={cold:.1f} ms (<= {cold_bound:.0f}):"
        f" {'PASS' if ok else 'FAIL'}\n"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
