"""Warm worker processes for the engine; every failure is fail-closed."""

import gc
import multiprocessing
from collections.abc import Callable, Sequence
from concurrent.futures import CancelledError, Future, ProcessPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from threading import Barrier, BoundedSemaphore, Lock
from typing import Final

from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import PrivacyEngine, Span

POOL_SIZE: Final = 2
CALL_TIMEOUT_SECONDS: Final = 2.0
#: Wait for a free worker; a call that gets none is refused, and the workers stay.
QUEUE_TIMEOUT_SECONDS: Final = 2.0
WARMUP_TIMEOUT_SECONDS: Final = 120.0

type EngineFactory = Callable[[], PrivacyEngine]


class RedactorUnavailableError(Exception):
    """No result: the caller must refuse to send anything."""

    def __init__(self) -> None:
        super().__init__("the redactor did not return a result")


@dataclass(slots=True)
class _Worker:
    """State of one worker process, created once by the initializer."""

    engine: PrivacyEngine
    barrier: Barrier


_WORKER: Final[list[_Worker]] = []


def _start_worker(factory: EngineFactory, barrier: Barrier) -> None:
    _WORKER[:] = [_Worker(factory(), barrier)]


def _warm_up() -> None:
    """Meet the other workers, so that each of them has loaded its models."""
    _WORKER[0].engine.analyze("warm up")
    _WORKER[0].barrier.wait(WARMUP_TIMEOUT_SECONDS)


def _analyze(text: str, profile: Profile, watchlist: tuple[WatchTerm, ...]) -> list[Span] | None:
    """Return None on any error: an exception could carry the text."""
    with suppress(Exception):
        return _WORKER[0].engine.analyze(text, profile, watchlist)
    return None


class RedactorPool:
    """Two warm processes with a hard time limit per call.

    The limit counts from the moment a worker is free. Counted from the call, many questions at
    once would look like a stuck worker, and killing the workers would refuse everything until
    new ones have loaded their models.
    """

    def __init__(
        self,
        factory: EngineFactory,
        timeout: float = CALL_TIMEOUT_SECONDS,
        queue_timeout: float = QUEUE_TIMEOUT_SECONDS,
    ) -> None:
        self._factory = factory
        self._timeout = timeout
        self._queue_timeout = queue_timeout
        self._free = BoundedSemaphore(POOL_SIZE)
        self._lock = Lock()
        self._executor, self._warming = self._launch()

    def _launch(self) -> tuple[ProcessPoolExecutor, list[Future[None]]]:
        # The semaphores of an earlier pool are part of reference cycles. When the collector
        # frees them just while new ones are registered, the resource tracker refuses the nested
        # call and the old ones leak, so they are freed first.
        gc.collect()
        context = multiprocessing.get_context("spawn")
        executor = ProcessPoolExecutor(
            POOL_SIZE,
            mp_context=context,
            initializer=_start_worker,
            initargs=(self._factory, context.Barrier(POOL_SIZE)),
        )
        return executor, [executor.submit(_warm_up) for _ in range(POOL_SIZE)]

    def wait_ready(self, timeout: float = WARMUP_TIMEOUT_SECONDS) -> None:
        """Block until every worker has loaded its models."""
        for future in list(self._warming):
            if _failed(future, timeout):
                raise RedactorUnavailableError

    def _recycle(self, failed: ProcessPoolExecutor) -> None:
        with self._lock:
            if self._executor is not failed:
                return
            _kill(failed)
            self._executor, self._warming = self._launch()

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        """Return the spans of a text or raise RedactorUnavailableError."""
        if not self._free.acquire(timeout=self._queue_timeout):
            raise RedactorUnavailableError
        try:
            return self._analyze(text, profile or Profile(), tuple(watchlist))
        finally:
            self._free.release()

    def _analyze(self, text: str, profile: Profile, watchlist: tuple[WatchTerm, ...]) -> list[Span]:
        with self._lock:
            executor, warming = self._executor, self._warming
        if not all(future.done() for future in warming):
            raise RedactorUnavailableError
        try:
            future = executor.submit(_analyze, text, profile, watchlist)
        except RuntimeError:
            self._recycle(executor)
            raise RedactorUnavailableError from None
        if _failed(future, self._timeout):
            self._recycle(executor)
            raise RedactorUnavailableError
        spans = future.result()
        if spans is None:
            raise RedactorUnavailableError
        return spans

    def close(self) -> None:
        """Stop the workers."""
        with self._lock:
            _kill(self._executor)


class DeferredPool:
    """A RedactorPool that starts with the application; until then every call is refused."""

    def __init__(self, factory: EngineFactory) -> None:
        self._factory = factory
        self._pool: RedactorPool | None = None

    def start(self) -> None:
        if self._pool is None:
            self._pool = RedactorPool(self._factory)

    def wait_ready(self) -> None:
        if self._pool is None:
            raise RedactorUnavailableError
        self._pool.wait_ready()

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        if self._pool is None:
            raise RedactorUnavailableError
        return self._pool.analyze(text, profile, watchlist)

    def close(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            pool.close()


def _failed[T](future: Future[T], timeout: float) -> bool:
    """Tell whether a call timed out, was cancelled or raised."""
    try:
        return future.exception(timeout) is not None
    except (TimeoutError, CancelledError):
        return True


def _kill(executor: ProcessPoolExecutor) -> None:
    """Kill the workers: a stuck one never reads a shutdown message."""
    for process in list((executor._processes or {}).values()):
        process.kill()
    executor.shutdown(wait=True, cancel_futures=True)
