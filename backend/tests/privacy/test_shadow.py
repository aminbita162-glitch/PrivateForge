"""D7: the shadow evaluator emits metrics only, never blocks and drops work under load."""

from __future__ import annotations

import asyncio
import time
import uuid

from app.core.crypto.registry import KeyService
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.ruleset import default_ruleset
from app.services.privacy.shadow import ShadowEvaluator, ShadowResult
from tests.privacy.fakes import FixedSensitivity, PrivacyWorld
from tests.privacy.test_gateway import SENSITIVE, TURNS, build
from tests.privacy.test_redaction import TOKEN, BrokenAnalyzer, SlowAnalyzer
from tests.timing import until

TEXT = f"mail sara@example.org, key {TOKEN}"
KEY = b"k" * 32


async def test_it_emits_differences_and_a_keyed_fingerprint_only() -> None:
    results: list[ShadowResult] = []
    engine = PrivacyEngine(default_ruleset())
    shadow = ShadowEvaluator(engine, KEY, results.append)
    active = [span for span in engine.analyze(TEXT) if span.kind != "EMAIL"]
    assert shadow.submit(TEXT, active)
    await until(lambda: len(results) == 1)
    assert results[0].differences == {"EMAIL": 1}
    assert len(results[0].fingerprint) == 64
    other = ShadowEvaluator(engine, b"o" * 32, results.append)
    assert other.submit(TEXT, active)
    await until(lambda: len(results) == 2)
    assert results[0].fingerprint != results[1].fingerprint
    for value in ("sara", TOKEN):
        assert value not in repr(results)
        assert value not in repr(vars(shadow))


async def test_it_never_blocks_and_drops_under_load() -> None:
    slow = SlowAnalyzer()
    results: list[ShadowResult] = []
    shadow = ShadowEvaluator(slow, KEY, results.append)
    started = time.monotonic()
    accepted = [shadow.submit("text", []) for _ in range(5)]
    assert time.monotonic() - started < 1
    assert accepted == [True, False, False, False, False]
    assert (shadow.dropped, results) == (4, [])
    slow.release.set()
    await until(lambda: len(results) == 1)


async def test_a_broken_candidate_changes_nothing(keys: KeyService) -> None:
    results: list[ShadowResult] = []
    world = PrivacyWorld(FixedSensitivity("SENSITIVE"))
    plain = await world.gateway(keys).prepare(uuid.UUID(int=1), SENSITIVE, TURNS, build)
    world.shadow = ShadowEvaluator(BrokenAnalyzer(), KEY, results.append)
    shadowed = await world.gateway(keys).prepare(uuid.UUID(int=1), SENSITIVE, TURNS, build)
    await until(lambda: not world.shadow or not world.shadow._tasks)
    await asyncio.sleep(0)
    assert shadowed.payload == plain.payload
    assert results == []
