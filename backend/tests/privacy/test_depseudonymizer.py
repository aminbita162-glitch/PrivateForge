"""G34: the streamed text equals the restored whole text for every split into deltas."""

from __future__ import annotations

from itertools import pairwise

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.privacy.depseudonymizer import HOLD_LIMIT, Depseudonymizer, restore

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
