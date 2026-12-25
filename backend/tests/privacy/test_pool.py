"""The process pool returns spans or fails closed."""

import gc
import multiprocessing
import time
import weakref
from collections.abc import Iterator

import pytest

from app.services.privacy.detectors.base import Detection
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.normalize import NormalizedText
from app.services.privacy.pool import RedactorPool, RedactorUnavailableError
from app.services.privacy.ruleset import default_ruleset


class ScriptedDetector:
    """Sleeps or fails when the text asks for it."""

    def detect(self, view: NormalizedText) -> list[Detection]:
        if "SLOW" in view.text:
            time.sleep(60)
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
