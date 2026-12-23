"""G34: the streamed text equals the restored whole text for every split into deltas."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from itertools import pairwise

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.privacy.depseudonymizer import (
    HOLD_LIMIT,
    HOLD_SECONDS,
    Depseudonymizer,
    restore,
    restored,
)
from app.services.providers.base import (
    DomainEvent,
    Done,
    ErrorCode,
    StreamError,
    TextDelta,
    Usage,
)
from tests.timing import ManualTime

KNOWN = {
    "<PERSON_1>": "Sara Example",
    "<EMAIL_1>": "sara@example.org",
    "<EMAIL_12>": "second@example.org",
    "<CUSTOM_1>": "a <PERSON_1> b",
}
SAMPLES = {
    "prose": ("Dear <PERSON_1>, use <EMAIL_12>.", "Dear Sara Example, use second@example.org."),
    "code": ("#include <vector>\nif (a<b && c<<2) {}", "#include <vector>\nif (a<b && c<<2) {}"),
    "html": ("<DIV><b><EMAIL_1></b></DIV>", "<DIV><b>sara@example.org</b></DIV>"),
    "json": ('{"to":"<EMAIL_1>","n":[1]}', '{"to":"sara@example.org","n":[1]}'),
    "unknown": ("<PERSON_2> <ORG_1>", "<PERSON_2> <ORG_1>"),
    "nested": ("<PER<PERSON_1>", "<PERSara Example"),
    "adjacent": ("<PERSON_1><EMAIL_1>", "Sara Examplesara@example.org"),
    "malformed": ("<_1> <PERSON_> <PERSON_1", "<_1> <PERSON_> <PERSON_1"),
    "secret": ("[SECRET:jwt:ab12]", "[SECRET:jwt:ab12]"),
    "not rescanned": ("<CUSTOM_1>", "a <PERSON_1> b"),
}


def stream(deltas: list[str]) -> str:
    machine = Depseudonymizer(KNOWN.get)
    return "".join([machine.feed(delta) for delta in deltas]) + machine.flush()


@pytest.mark.parametrize(("text", "expected"), SAMPLES.values(), ids=SAMPLES.keys())
def test_every_split_point_gives_the_expected_text(text: str, expected: str) -> None:
    assert restore(text, KNOWN.get) == expected
    assert stream(list(text)) == expected
    for first in range(len(text) + 1):
        for second in range(first, len(text) + 1):
            assert stream([text[:first], text[first:second], text[second:]]) == expected


@given(data=st.data())
def test_random_text_and_random_splits(data: st.DataObject) -> None:
    piece = st.one_of(
        st.sampled_from([*KNOWN, "<PERSON_9>", "<vector>", "<", "_", ">", "<A", "7"]),
        st.text(max_size=5),
    )
    text = "".join(data.draw(st.lists(piece, max_size=12)))
    cuts = data.draw(st.lists(st.integers(0, len(text)), max_size=8))
    edges = [0, *sorted(cuts), len(text)]
    assert stream([text[left:right] for left, right in pairwise(edges)]) == restore(text, KNOWN.get)


def test_a_long_candidate_is_released_at_the_limit() -> None:
    machine = Depseudonymizer(KNOWN.get)
    assert machine.feed("<" + "A" * (HOLD_LIMIT - 2)) == ""
    assert machine.holding
    assert machine.feed("A") == "<" + "A" * (HOLD_LIMIT - 1)
    assert not machine.holding


def test_flush_releases_held_text_once() -> None:
    machine = Depseudonymizer(KNOWN.get)
    assert machine.feed("hi <PERS") == "hi "
    assert machine.flush() == "<PERS"
    assert machine.flush() == ""
    assert machine.feed("ON_1>") == "ON_1>"


async def collect(
    events: list[DomainEvent], pause_before: int = -1, pause: float = 0.0
) -> list[DomainEvent]:
    time = ManualTime()

    async def source() -> AsyncGenerator[DomainEvent]:
        for number, event in enumerate(events):
            if number == pause_before:
                await time.sleep(pause)
            yield event

    async def run() -> list[DomainEvent]:
        async with aclosing(source()) as upstream:
            machine = Depseudonymizer(KNOWN.get)
            return [event async for event in restored(upstream, machine, time.sleep)]

    task = asyncio.create_task(run())
    while not task.done():
        await time.pass_time(0.1)
    return task.result()


async def test_the_adapter_restores_across_deltas() -> None:
    events: list[DomainEvent] = [TextDelta("Hi <PER"), TextDelta("SON_1>"), Usage(1, 2), Done()]
    assert await collect(events) == [
        TextDelta("Hi "),
        TextDelta("Sara Example"),
        Usage(1, 2),
        Done(),
    ]


@pytest.mark.parametrize("end", [Done(), StreamError(ErrorCode.PROVIDER_5XX), Usage(1, 1)])
async def test_held_text_comes_before_the_end(end: DomainEvent) -> None:
    assert await collect([TextDelta("<PER"), end]) == [TextDelta("<PER"), end]


async def test_a_stream_without_an_end_event_is_flushed() -> None:
    assert await collect([TextDelta("a<")]) == [TextDelta("a"), TextDelta("<")]


async def test_held_text_is_released_after_the_hold_time() -> None:
    parts: list[DomainEvent] = [TextDelta("<PERSON_"), TextDelta("1>")]
    assert await collect(parts, 1, HOLD_SECONDS / 3) == [TextDelta("Sara Example")]
    assert await collect(parts, 1, HOLD_SECONDS * 3) == [TextDelta("<PERSON_"), TextDelta("1>")]
