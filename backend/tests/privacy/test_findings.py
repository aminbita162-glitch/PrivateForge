"""A text is checked once per conversation, and never less than that."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import pytest

from app.core.crypto.registry import KeyService
from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.findings import Findings
from app.services.privacy.gateway import Origin
from app.services.privacy.redaction import PrivacyError
from app.services.privacy.ruleset import default_ruleset
from app.services.providers.base import Turn
from app.services.usersettings import UserSettings, WatchItem
from tests.privacy.fakes import FixedSensitivity, FixedSettings, PrivacyWorld
from tests.privacy.test_gateway import ONE, ORIGIN, SENSITIVE, TURNS, build, make_gate

TWO = uuid.UUID(int=22)
LONGER = (*TURNS, Turn("assistant", "Done, omid@example.org"), Turn("user", "neda@example.org"))
FALCON = (WatchTerm("falcon"),)


def spans(count: int) -> list[Span]:
    return [Span(n, n + 1, "EMAIL", SpanClass.P, f"v{n}") for n in range(count)]


class CountingAnalyzer:
    """The real engine; `broken` lets it fail like a pool without workers."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.broken = False
        self._engine = PrivacyEngine(default_ruleset())

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        self.texts.append(text)
        if self.broken:
            raise RuntimeError
        return self._engine.analyze(text, profile, watchlist)


async def test_only_new_turns_are_checked_and_the_payload_is_the_same(keys: KeyService) -> None:
    counting = CountingAnalyzer()
    gate = make_gate(keys, counting)
    await gate.prepare()
    counting.texts.clear()
    outgoing = await gate.prepare(turns=LONGER)
    assert counting.texts == [turn.content for turn in LONGER[2:]]
    fresh = make_gate(keys)
    await fresh.prepare()
    expected = await fresh.prepare(turns=LONGER)
    assert outgoing.payload.sha256() == expected.payload.sha256()
    assert outgoing.report == expected.report
    assert outgoing.report.counts == {"EMAIL": 5}


async def test_a_changed_text_is_checked_again(keys: KeyService) -> None:
    counting = CountingAnalyzer()
    gate = make_gate(keys, counting)
    await gate.prepare()
    counting.texts.clear()
    changed = (TURNS[0], Turn("user", TURNS[1].content + " and neda@example.org"))
    outgoing = await gate.prepare(turns=changed)
    assert counting.texts == [changed[1].content]
    assert outgoing.payload.turns[1].content == "Write to <EMAIL_1> and <EMAIL_2> and <EMAIL_3>"


async def test_a_changed_watchlist_checks_everything_again(keys: KeyService) -> None:
    counting, settings = CountingAnalyzer(), FixedSettings()
    world = PrivacyWorld(FixedSensitivity("SENSITIVE"), settings=settings)
    gateway = world.gateway(keys, counting)
    await gateway.prepare(ORIGIN, SENSITIVE, TURNS, build)
    settings.value = UserSettings(watchlist=(WatchItem(text="politely"),))
    counting.texts.clear()
    outgoing = await gateway.prepare(ORIGIN, SENSITIVE, TURNS, build)
    assert counting.texts == [turn.content for turn in TURNS]
    assert outgoing.payload.turns[0].content == "Answer <EMAIL_1> <CUSTOM_1>."


async def test_a_broken_redactor_still_refuses_a_new_question(keys: KeyService) -> None:
    counting = CountingAnalyzer()
    gate = make_gate(keys, counting)
    await gate.prepare()
    counting.broken = True
    for _ in range(2):
        with pytest.raises(PrivacyError):
            await gate.prepare(turns=LONGER)
    # The failure was not kept: with a working engine the text is checked.
    counting.broken = False
    counting.texts.clear()
    await gate.prepare(turns=LONGER)
    assert counting.texts == [turn.content for turn in LONGER[2:]]


async def test_conversations_share_nothing_and_a_deleted_one_leaves_nothing(
    keys: KeyService,
) -> None:
    counting = CountingAnalyzer()
    gate = make_gate(keys, counting)
    await gate.prepare()
    counting.texts.clear()
    await gate.gateway.prepare(Origin(TWO, ORIGIN.user_id), SENSITIVE, TURNS, build)
    assert len(counting.texts) == 2
    gate.gateway.forget(ONE)
    assert len(gate.gateway._findings) == 2
    counting.texts.clear()
    await gate.prepare()
    assert len(counting.texts) == 2


async def test_nothing_is_kept_when_the_placeholders_were_refused(keys: KeyService) -> None:
    gate = make_gate(keys)
    gate.pseudonyms.always_busy = True
    with pytest.raises(PrivacyError):
        await gate.prepare()
    assert len(gate.gateway._findings) == 0


def test_the_least_used_text_makes_room() -> None:
    findings = Findings(max_texts=2)
    findings.keep(ONE, "a", (), spans(1))
    findings.keep(ONE, "b", (), [])
    assert findings.get(ONE, "a", ()) == tuple(spans(1))
    findings.keep(ONE, "c", (), [])
    assert findings.get(ONE, "b", ()) is None
    assert findings.get(ONE, "a", ()) is not None
    # No findings is a result as well.
    assert findings.get(ONE, "c", ()) == ()


def test_the_number_of_findings_is_limited() -> None:
    findings = Findings(max_spans=5)
    findings.keep(ONE, "huge", (), spans(6))
    assert len(findings) == 0
    findings.keep(ONE, "a", (), spans(3))
    findings.keep(ONE, "a", (), spans(3))
    findings.keep(TWO, "b", FALCON, spans(2))
    assert len(findings) == 2
    findings.keep(TWO, "c", (), spans(1))
    assert findings.get(ONE, "a", ()) is None
    assert findings.get(TWO, "b", FALCON) is not None
    assert findings.get(TWO, "b", ()) is None
    findings.forget(TWO)
    assert len(findings) == 0
    # The count went down as well: there is room for five again.
    findings.keep(ONE, "d", (), spans(5))
    assert len(findings) == 1


def test_a_text_with_half_a_character_has_a_key() -> None:
    findings = Findings()
    findings.keep(ONE, "\ud83d", (), [])
    assert findings.get(ONE, "\ud83d", ()) == ()
