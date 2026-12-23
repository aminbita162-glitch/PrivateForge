"""Engine, overlap resolution, coding profile and masking properties."""

from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import PrivacyEngine, Span, resolve
from app.services.privacy.masker import mask, secret_tag
from app.services.privacy.ruleset import default_ruleset
from tests.privacy.samples import ALNUM, card_number, national_id, secret_samples

ENGINE = PrivacyEngine(default_ruleset())
PEPPER = bytes(range(32))
SHA = "3f786850e387550fdab836ed7e6dc881de23001b"
CODING = Profile(coding=True)


class MemoryPseudonyms:
    """In-memory twin of the pseudonym map."""

    def __init__(self) -> None:
        self._known: dict[tuple[str, str], str] = {}

    def placeholder(self, kind: str, value: str) -> str:
        count = sum(known == kind for known, _ in self._known) + 1
        return self._known.setdefault((kind, value), f"<{kind}_{count}>")


def _mask(text: str, pseudonyms: MemoryPseudonyms | None = None) -> str:
    return mask(text, ENGINE.analyze(text), PEPPER, pseudonyms or MemoryPseudonyms())


def _kinds(text: str, profile: Profile | None = None) -> list[str]:
    return [span.kind for span in ENGINE.analyze(text, profile)]


def test_secrets_and_pii_are_masked() -> None:
    masked = _mask("mail a.b@example.org, password: hunter22")
    tag = secret_tag("hunter22", PEPPER)
    assert masked == f"mail <EMAIL_1>, password: [SECRET:password:{tag}]"


def test_equal_values_share_a_placeholder_across_spellings() -> None:
    pseudonyms = MemoryPseudonyms()
    assert _mask("09123456789 / +98 912 345 6789", pseudonyms) == "<PHONE_1> / <PHONE_1>"
    assert _mask("09123456789, 09123456780", pseudonyms) == "<PHONE_1>, <PHONE_2>"


def test_secret_tag_ignores_separators_and_needs_a_pepper() -> None:
    assert secret_tag("ab-cd ef", PEPPER) == secret_tag("abcdef", PEPPER)
    assert secret_tag("abcdef", PEPPER) != secret_tag("abcdef", b"other")
    with pytest.raises(ValueError, match="pepper"):
        secret_tag("abc", b"")


def test_secret_wins_over_longer_pii_and_the_rest_stays_masked() -> None:
    text = "aaaaSSSSbbbb"
    spans = [Span(0, 12, "ADDR", SpanClass.P, text), Span(4, 8, "token", SpanClass.S, "SSSS")]
    result = [(item.start, item.end, item.kind) for item in resolve(text, spans)]
    assert result == [(0, 4, "ADDR"), (4, 8, "token"), (8, 12, "ADDR")]


def test_longer_span_wins_within_a_class() -> None:
    text = "0123456789"
    spans = [Span(2, 5, "NID", SpanClass.P, "234"), Span(0, 10, "CARD", SpanClass.P, text)]
    assert [item.kind for item in resolve(text, spans)] == ["CARD"]


_spans = st.lists(
    st.builds(
        lambda start, size, kind, secret: Span(
            start, start + size, kind, SpanClass.S if secret else SpanClass.P, "v"
        ),
        st.integers(0, 30),
        st.integers(1, 10),
        st.sampled_from(["aa", "bb"]),
        st.booleans(),
    ),
    max_size=8,
)


@given(spans=_spans, data=st.data())
def test_resolution_is_deterministic_disjoint_and_complete(
    spans: list[Span], data: st.DataObject
) -> None:
    text = "x" * 40
    result = resolve(text, spans)
    assert resolve(text, data.draw(st.permutations(spans))) == result
    assert all(a.end <= b.start for a, b in pairwise(result))
    covered = {index for item in result for index in range(item.start, item.end)}
    assert covered == {index for item in spans for index in range(item.start, item.end)}


@pytest.mark.parametrize("spans", [[(0, 3), (2, 4)], [(0, 9)]])
def test_mask_rejects_bad_spans(spans: list[tuple[int, int]]) -> None:
    items = [Span(start, end, "NID", SpanClass.P, "v") for start, end in spans]
    with pytest.raises(ValueError, match="spans overlap"):
        mask("abcd", items, PEPPER, MemoryPseudonyms())


def test_span_repr_hides_the_value() -> None:
    assert "hunter22" not in repr(ENGINE.analyze("password: hunter22"))


def test_coding_profile_keeps_hashes_and_still_finds_secrets() -> None:
    uuid = "123e4567-e89b-12d3-a456-426614174000"
    integrity = "sha512-" + ALNUM + ALNUM[::-1] + "=="
    code = f"commit {SHA}\nid {uuid}\nintegrity: {integrity}\ncolor #ff00aa\nblob {SHA}"
    assert _kinds(code, CODING) == []
    assert _kinds(SHA) == ["high_entropy"]
    assert _kinds(f'token = "{SHA}"', CODING) == ["token"]
    assert _kinds(secret_samples()["github_token"], CODING) == ["github_token"]


def test_entropy_threshold_is_higher_inside_fences() -> None:
    token = ALNUM[:24]
    assert _kinds(f"see {token}", CODING) == ["high_entropy"]
    assert _kinds(f"```\nsee {token}\n```", CODING) == []
    assert _kinds(f"```\nsee {token}\n```") == ["high_entropy"]


def test_internal_hosts_follow_the_project_switch() -> None:
    text = "10.0.0.5 db.internal"
    assert _kinds(text) == ["IP", "HOST"]
    assert _kinds(text, Profile(coding=True, mask_internal_hosts=False)) == []


def test_watchlist_is_applied_per_call() -> None:
    spans = ENGINE.analyze("about Bluebird", watchlist=[WatchTerm("bluebird")])
    assert [(item.kind, item.value) for item in spans] == [("CUSTOM", "Bluebird")]


def test_host_of_url_credentials_is_not_an_address() -> None:
    spans = ENGINE.analyze("postgres://app:hunter22@db.example.com/x")
    assert [(item.kind, item.value) for item in spans] == [("url_password", "hunter22")]


def test_forged_mask_tokens_do_not_hide_a_secret() -> None:
    masked = _mask(f"[SECRET:nonsense:{ALNUM}] password: hunter22")
    assert ALNUM not in masked
    assert "hunter22" not in masked


_values = st.sampled_from(
    [
        *secret_samples().values(),
        national_id("012345678"),
        card_number("603799123456789"),
        "09123456789",
        "jane@example.org",
        "password: hunter22",
        "\u0631\u0645\u0632: hunter22",
        "10.1.2.3",
    ]
)
_filler = st.text(alphabet="ab \u0633\u06cc\u200c\u0301.,:=\"'<>[]()\n17-_/@", max_size=12)
_texts = st.lists(st.one_of(_values, _filler), max_size=6).map(" ".join)


@settings(max_examples=300, deadline=None)
@given(_texts)
def test_masking_is_idempotent(text: str) -> None:
    masked = _mask(text)
    assert _mask(masked) == masked


@settings(max_examples=200, deadline=None)
@given(before=_filler, after=_filler, secret=st.sampled_from(sorted(secret_samples().values())))
def test_masked_text_never_contains_the_secret(before: str, after: str, secret: str) -> None:
    assert secret not in _mask(f"{before} {secret} {after}")


@settings(max_examples=200, deadline=None)
@given(_texts)
def test_text_outside_the_spans_is_untouched(text: str) -> None:
    spans = ENGINE.analyze(text)
    masked = _mask(text)
    position = 0
    for start, end in zip(
        [0, *(span.end for span in spans)],
        [*(span.start for span in spans), len(text)],
        strict=True,
    ):
        found = masked.find(text[start:end], position)
        assert found >= position
        position = found + end - start
