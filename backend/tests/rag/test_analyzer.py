"""Persian analyzer of C9: every way to type a word gives one term."""

from __future__ import annotations

import pytest

from app.services.rag.analyzer import MAX_TOKEN, tokens

ZWNJ = "\u200c"


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("\u0643\u062a\u0627\u0628", "\u06a9\u062a\u0627\u0628"),  # Arabic kaf
        ("\u0639\u0644\u064a", "\u0639\u0644\u06cc"),  # Arabic ya
        ("\u0645\u064f\u062f\u0650\u06cc\u0631", "\u0645\u062f\u06cc\u0631"),  # short vowels
        ("\ufeb3\ufefc\u0645", "\u0633\u0644\u0627\u0645"),  # presentation forms
        ("\u06f1\u06f4\u06f0\u06f3", "1403"),  # Persian digits
        ("\u0661\u0662", "12"),  # Arabic-Indic digits
        ("CAFE\u0301", "cafe"),
    ],
)
def test_spellings_meet(one: str, other: str) -> None:
    assert tokens(one) == tokens(other)
    assert tokens(one)


def test_split_at_space_and_zwnj_without_stopwords() -> None:
    books, mine = "\u06a9\u062a\u0627\u0628", "\u0645\u0646"
    plural = "\u0647\u0627\u06cc"
    assert tokens(f"{books}{ZWNJ}{plural} {mine}") == [books]
    assert tokens("What is the draft of the boat?") == ["draft", "boat"]


def test_names_in_code_count_by_their_parts() -> None:
    assert tokens("retryHttpCall(max_attempts)") == [
        "retryhttpcall",
        "retry",
        "http",
        "call",
        "max",
        "attempts",
    ]


def test_encoded_data_is_no_word() -> None:
    assert tokens("x" * (MAX_TOKEN + 1)) == []
    assert tokens("") == []
