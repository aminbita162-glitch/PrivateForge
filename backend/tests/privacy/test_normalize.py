"""Normalization views and their offset map."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.privacy.normalize import NormalizedText, normalize


def _masked(view: NormalizedText, start: int, end: int) -> str:
    left, right = view.original_span(start, end)
    return view.original[:left] + "#" + view.original[right:]


def test_ascii_text_is_unchanged() -> None:
    view = normalize("plain text 123")
    assert view.text == view.skeleton == view.numeric == "plain text 123"
    assert view.original_span(6, 10) == (6, 10)


@pytest.mark.parametrize(
    "digits",
    [
        "\u06f0\u06f1\u06f2\u06f3",
        "\u0660\u0661\u0662\u0663",
        "\uff10\uff11\uff12\uff13",
    ],
)
def test_digits_become_ascii(digits: str) -> None:
    assert normalize(digits).text == "0123"


def test_arabic_ya_and_kaf_are_unified() -> None:
    assert normalize("\u0643\u064a\u0649").text == "\u06a9\u06cc\u06cc"


@pytest.mark.parametrize(
    "hidden",
    ["\u200b", "\u200c", "\u200d", "\u202e", "\u2066", "\u2060", "\ufeff", "\u00ad", "\ufe0f"],
)
def test_invisible_characters_are_dropped_and_masked_with_the_span(hidden: str) -> None:
    view = normalize(f"x ab{hidden}cd y")
    assert view.text == "x abcd y"
    assert _masked(view, 2, 6) == "x # y"


def test_expanding_character_maps_every_output_to_its_source() -> None:
    view = normalize("a\ufb01b")
    assert view.text == "afib"
    assert view.original_span(1, 2) == (1, 2)
    assert view.original_span(2, 3) == (1, 2)


def test_combining_marks_stay_with_their_base() -> None:
    view = normalize("e\u0301x")
    assert view.text == "\u00e9x"
    assert view.original_span(0, 1) == (0, 2)


def test_lookalikes_fold_only_in_the_skeleton() -> None:
    view = normalize("\u0410KI\u0391")
    assert view.text == "\u0410KI\u0391"
    assert view.skeleton == "AKIA"


def test_digit_lookalikes_fold_only_in_digit_dominated_runs() -> None:
    assert normalize("4l11 11O1 1111 1I11").numeric == "4111 1101 1111 1111"
    assert normalize("S1B2 3456").numeric == "5182 3456"
    assert normalize("lollilol").numeric == "lollilol"


@pytest.mark.parametrize(("start", "end"), [(0, 0), (2, 1), (-1, 1), (0, 4)])
def test_invalid_span_is_rejected(start: int, end: int) -> None:
    with pytest.raises(ValueError, match="span is empty"):
        normalize("abc").original_span(start, end)


@given(st.text())
def test_views_and_offsets_are_aligned(original: str) -> None:
    view = normalize(original)
    size = len(view.text)
    assert len(view.skeleton) == len(view.numeric) == size
    assert len(view.starts) == len(view.ends) == size
    assert list(view.starts) == sorted(view.starts)
    assert list(view.ends) == sorted(view.ends)
    assert all(
        0 <= start < end <= len(original) for start, end in zip(view.starts, view.ends, strict=True)
    )


@given(
    before=st.text(alphabet="abc \u06cc\u200c\u0301", max_size=20),
    after=st.text(alphabet="abc \u06cc\u200c", max_size=20),
)
def test_masking_a_mapped_span_keeps_the_surrounding_text(before: str, after: str) -> None:
    original = f"{before} TOKEN {after}"
    view = normalize(original)
    start = view.text.index("TOKEN")
    assert _masked(view, start, start + 5) == f"{before} # {after}"
