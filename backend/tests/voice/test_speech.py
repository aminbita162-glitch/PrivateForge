"""What is read aloud: markdown to sentences with a language."""

from __future__ import annotations

import time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.voice.glossary import MAX_PROMPT_CHARS, prompt_of
from app.services.voice.speech import MAX_SEGMENT_CHARS, segments

#: "This is a test." and "Use the ... tool." in Persian script.
TEST_FA = "\u0627\u06cc\u0646 \u06cc\u06a9 \u0622\u0632\u0645\u0627\u06cc\u0634 \u0627\u0633\u062a."
TOOL_FA = (
    "\u0627\u0632 \u0627\u0628\u0632\u0627\u0631 Kubernetes "
    "\u0627\u0633\u062a\u0641\u0627\u062f\u0647 \u06a9\u0646."
)


def read(markdown: str) -> list[tuple[str, str]]:
    return [(item.text, item.language) for item in segments(markdown)]


def test_markdown_becomes_plain_sentences() -> None:
    markdown = (
        "# A *big* title\n\n"
        "First sentence. Second with `code_name` and [a link](https://example.test/x?y=1)!\n"
        "- item one\n  > quoted **words** [1]\n"
        "---\n"
        "![a chart](chart.png) See https://example.test/path for <b>more</b>\n"
    )
    assert read(markdown) == [
        ("A big title", "en"),
        ("First sentence.", "en"),
        ("Second with code name and a link!", "en"),
        ("item one", "en"),
        ("quoted words", "en"),
        ("a chart See for more", "en"),
    ]


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_code_blocks_are_not_read(fence: str) -> None:
    assert read(f"before\n{fence}python\nprint(1)\n{fence}\nafter") == [
        ("before", "en"),
        ("after", "en"),
    ]
    assert read(f"before\n{fence}\nprint(1)\nstill code") == [("before", "en")]


def test_tables_are_read_cell_by_cell() -> None:
    assert read("| Name | Port |\n| --- | :-: |\n| web | 443 |") == [
        ("Name Port", "en"),
        ("web 443", "en"),
    ]


def test_masked_secrets_are_not_spelled_out() -> None:
    assert read("The key [SECRET:GITHUB_TOKEN:a1b2] is gone") == [("The key is gone", "en")]


def test_every_sentence_has_its_language() -> None:
    assert read(f"{TEST_FA} This is English. {TOOL_FA}") == [
        (TEST_FA, "fa"),
        ("This is English.", "en"),
        (TOOL_FA, "fa"),
    ]


def test_a_number_keeps_the_language_before_it() -> None:
    assert read(f"12\n{TEST_FA}\n34") == [("12", "en"), (TEST_FA, "fa"), ("34", "fa")]


@pytest.mark.parametrize("markdown", ["", "  \n", "***", "```\ncode\n```", "[1] ... !"])
def test_nothing_to_read(markdown: str) -> None:
    assert segments(markdown) == []


def test_long_sentences_are_cut_between_words() -> None:
    found = segments("word " * 200)
    assert len(found) > 1
    assert all(len(item.text) <= MAX_SEGMENT_CHARS for item in found)
    assert " ".join(item.text for item in found) == ("word " * 200).strip()


@given(st.text(alphabet="ab .!?[]()<>*_`~|#-\n\u0633\u0627", max_size=300))
def test_segments_are_short_and_never_empty(markdown: str) -> None:
    for item in segments(markdown):
        assert 0 < len(item.text) <= MAX_SEGMENT_CHARS
        assert item.text == item.text.strip()


@pytest.mark.parametrize(
    "part", ["[", "](", "<a", "![x](", "`", "http://", "# ", "a_|", "[SECRET:"]
)
def test_hostile_text_takes_no_time(part: str) -> None:
    text = part * (200_000 // len(part))
    started = time.perf_counter()
    segments(text)
    assert time.perf_counter() - started < 5


def test_glossary_prompt() -> None:
    assert prompt_of(["Kubernetes", "  pg   vector ", "", 7]) == "Kubernetes, pg vector"
    for nothing in (None, "text", [], [""], {"a": 1}):
        assert prompt_of(nothing) is None
    many = prompt_of([f"term{index}" for index in range(500)])
    assert many is not None
    assert many.startswith("term0, term1")
    assert MAX_PROMPT_CHARS - 20 < len(many) <= MAX_PROMPT_CHARS
