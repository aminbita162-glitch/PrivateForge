"""The process pool returns spans or fails closed."""

import gc
import multiprocessing
import time
import weakref
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.services.privacy.detectors.base import Detection
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.normalize import NormalizedText
from app.services.privacy.pool import POOL_SIZE, RedactorPool, RedactorUnavailableError
from app.services.privacy.ruleset import default_ruleset


class ScriptedDetector:
    """Sleeps or fails when the text asks for it."""

    def detect(self, view: NormalizedText) -> list[Detection]:
        if "SLOW" in view.text:
            time.sleep(60)
        if "BUSY" in view.text:
            time.sleep(0.4)
        if "FAIL" in view.text:
            raise RuntimeError(view.text)
        return []


def build_engine() -> PrivacyEngine:
    return PrivacyEngine(default_ruleset(), ner=ScriptedDetector())


def build_broken_engine() -> PrivacyEngine:
    raise RuntimeError


@pytest.fixture(scope="module")
def pool() -> Iterator[RedactorPool]:
    instance = RedactorPool(build_engine)
    instance.wait_ready()
    yield instance
    instance.close()


def test_pool_returns_spans(pool: RedactorPool) -> None:
    pool.wait_ready()
    assert [span.kind for span in pool.analyze("password: hunter22")] == ["password"]


def test_engine_error_fails_closed_without_the_text(pool: RedactorPool) -> None:
    pool.wait_ready()
    with pytest.raises(RedactorUnavailableError) as caught:
        pool.analyze("FAIL hunter22")
    assert "hunter22" not in repr(caught.value)
    assert caught.value.__cause__ is None
    assert [span.kind for span in pool.analyze("password: hunter22")] == ["password"]


def test_timeout_fails_closed_and_recycles_the_pool(pool: RedactorPool) -> None:
    pool.wait_ready()
    started = time.monotonic()
    with pytest.raises(RedactorUnavailableError):
        pool.analyze("SLOW")
    assert time.monotonic() - started < 30
    pool.wait_ready()
    assert [span.kind for span in pool.analyze("password: hunter22")] == ["password"]


def test_many_calls_at_once_are_no_stuck_worker() -> None:
    """Eight calls of 0.4 s take 1.6 s on two workers; each one alone is within its limit."""
    busy = RedactorPool(build_engine, timeout=1.2, queue_timeout=20)
    try:
        busy.wait_ready()
        workers = busy._executor
        with ThreadPoolExecutor(8) as threads:
            found = list(threads.map(busy.analyze, ["BUSY password: hunter22"] * 8))
        assert [[span.kind for span in spans] for spans in found] == [["password"]] * 8
        assert busy._executor is workers
    finally:
        busy.close()


def test_a_call_without_a_free_worker_is_refused_and_the_workers_stay(pool: RedactorPool) -> None:
    pool.wait_ready()
    workers = pool._executor
    impatient = pytest.MonkeyPatch()
    impatient.setattr(pool, "_queue_timeout", 0.01)
    held = [pool._free.acquire() for _ in range(POOL_SIZE)]
    try:
        with pytest.raises(RedactorUnavailableError):
            pool.analyze("text")
    finally:
        for _ in held:
            pool._free.release()
        impatient.undo()
    assert pool._executor is workers
    assert pool.analyze("text") == []


def test_calls_fail_closed_while_workers_are_warming_up() -> None:
    cold = RedactorPool(build_engine)
    try:
        with pytest.raises(RedactorUnavailableError):
            cold.analyze("text")
    finally:
        cold.close()


def test_leftovers_of_an_earlier_pool_are_freed_before_a_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Freed later, their semaphores could meet the registration of the new ones."""

    class Leftover:
        def __init__(self) -> None:
            self.cycle = self

    class StoppedError(Exception):
        pass

    alive: list[bool] = []

    def get_context(_method: str) -> None:
        alive.append(leftover() is not None)
        raise StoppedError

    monkeypatch.setattr(multiprocessing, "get_context", get_context)
    gc.disable()
    try:
        leftover = weakref.ref(Leftover())
        assert leftover() is not None
        with pytest.raises(StoppedError):
            RedactorPool(build_engine)
    finally:
        gc.enable()
    assert alive == [False]


def test_failed_start_is_reported_and_stays_closed() -> None:
    broken = RedactorPool(build_broken_engine)
    try:
        with pytest.raises(RedactorUnavailableError):
            broken.wait_ready()
        with pytest.raises(RedactorUnavailableError):
            broken.analyze("text")
    finally:
        broken.close()
