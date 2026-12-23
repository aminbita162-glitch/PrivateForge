"""The request path refuses everything the engine could not check (Phase 10 D1, D5)."""

from __future__ import annotations

import threading
from collections.abc import Sequence

import pytest

from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.redaction import PrivacyError, Redactor, Report
from app.services.privacy.ruleset import default_ruleset

PEPPER = b"p" * 32
TOKEN = "ghp_" + "a1B2" * 9


class BrokenAnalyzer:
    """Fails with an error that carries the text."""

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        raise RuntimeError(text)


class SlowAnalyzer:
    """Blocks until the test releases it."""

    def __init__(self) -> None:
        self.release = threading.Event()

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        self.release.wait(10)
        return []


@pytest.fixture
def redactor() -> Redactor:
    return Redactor(PrivacyEngine(default_ruleset()), PEPPER)


async def test_ingress_removes_secrets_and_keeps_personal_data(redactor: Redactor) -> None:
    masked = await redactor.mask_secrets(f"key {TOKEN} of sara@example.org")
    assert TOKEN not in masked.text
    assert masked.text.startswith("key [SECRET:")
    assert masked.text.endswith("] of sara@example.org")
    assert masked.report.secrets_masked == 1
    assert sum(masked.report.counts.values()) == 1
    assert "sara" not in repr(masked)


async def test_masked_text_is_stable_when_it_is_masked_again(redactor: Redactor) -> None:
    once = await redactor.mask_secrets(f"key {TOKEN}")
    again = await redactor.mask_secrets(once.text)
    assert again.text == once.text
    assert again.report == Report()


async def test_empty_text_needs_no_engine() -> None:
    assert (await Redactor(BrokenAnalyzer(), PEPPER).mask_secrets("")).text == ""


async def test_an_engine_error_refuses_without_the_text() -> None:
    with pytest.raises(PrivacyError) as excinfo:
        await Redactor(BrokenAnalyzer(), PEPPER).mask_secrets(TOKEN)
    assert (excinfo.value.status_code, excinfo.value.code) == (503, "REDACTOR_UNAVAILABLE")
    assert excinfo.value.details == {"hint": "LOCAL_ONLY"}
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


async def test_a_slow_engine_refuses() -> None:
    slow = SlowAnalyzer()
    try:
        with pytest.raises(PrivacyError):
            await Redactor(slow, PEPPER, limit_s=0.05).mask_secrets("text")
    finally:
        slow.release.set()


def test_reports_add_up() -> None:
    total = Report({"EMAIL": 1, "jwt": 1}, 1) + Report({"EMAIL": 2}, 0)
    assert total == Report({"EMAIL": 3, "jwt": 1}, 1)
