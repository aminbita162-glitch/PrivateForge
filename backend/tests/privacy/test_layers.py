"""Entropy, context cue, watchlist and general PII layers."""

import pytest

from app.services.privacy.detectors.context_cues import ContextCueDetector
from app.services.privacy.detectors.entropy import EntropyDetector, shannon_entropy
from app.services.privacy.detectors.signatures import SignatureDetector
from app.services.privacy.detectors.watchlist import WatchlistDetector, WatchTerm
from app.services.privacy.normalize import normalize
from app.services.privacy.ruleset import default_ruleset
from tests.privacy.samples import ALNUM

HEX = "9f86d081884c7d659a2feaa0c55ad015"
WORDS = "apple river stone cloud tiger maple ocean pencil winter garden silver rocket"


def test_shannon_entropy() -> None:
    assert shannon_entropy("aaaa") == 0
    assert shannon_entropy("abab") == 1
    assert shannon_entropy("abcd") == 2


@pytest.mark.parametrize("token", [ALNUM, ALNUM[:20], HEX, HEX.upper(), ALNUM[:22] + "=="])
def test_random_tokens_are_reported(token: str) -> None:
    found = EntropyDetector().detect(normalize(f"value {token} end"))
    assert [item.value for item in found] == [token]


@pytest.mark.parametrize(
    "text",
    [ALNUM[:19], "a" * 40, "12345678901234567890", "ThisIsAVeryLongClassNameInCode", "Aa1" * 10,
     "src/components/buttons/primary", "0" * 31 + "1"],
)  # fmt: skip
def test_regular_tokens_are_not_reported(text: str) -> None:
    assert EntropyDetector().detect(normalize(text)) == []


def test_token_after_an_assignment_is_reported() -> None:
    assert [item.value for item in EntropyDetector().detect(normalize(f"KEY={ALNUM}"))] == [ALNUM]


def test_thresholds_are_configurable() -> None:
    assert EntropyDetector(base64_threshold=6.0).detect(normalize(ALNUM)) == []
    assert EntropyDetector(hex_threshold=4.0).detect(normalize(HEX)) == []


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("the password is hunter22.", "hunter22"),
        ("Password for admin is S3cret!x", "S3cret!x"),
        ("رمز عبور: hunter22", "hunter22"),
        ("رمز عبور من hunter22 است", "hunter22"),
        ("پسورد = abc!defg", "abc!defg"),
        ("رمز عبور: hunter22!", "hunter22!"),
        ("کلید «zz11yy22» را بزن", "zz11yy22"),
        ("توکن سرور برابر با zz11yy22", "zz11yy22"),
        (f"recovery phrase: {WORDS}", WORDS),
        (f"عبارت بازیابی: {WORDS}", WORDS),
    ],
)
def test_cues_return_the_value(text: str, value: str) -> None:
    found = ContextCueDetector(default_ruleset()).detect(normalize(text))
    assert value in {item.value for item in found}


@pytest.mark.parametrize(
    "text",
    ["the password is required", "the token was invalid", "رمز عبور را فراموش کردم",
     "کلید موفقیت تلاش است", "password is well-known"],
)  # fmt: skip
def test_prose_after_a_cue_is_ignored(text: str) -> None:
    assert ContextCueDetector(default_ruleset()).detect(normalize(text)) == []


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("mail jane.doe+x@example.co.uk.", "EMAIL", "jane.doe+x@example.co.uk"),
        ("host 10.20.30.40:80", "IP", "10.20.30.40"),
        ("172.16.0.1", "IP", "172.16.0.1"),
        ("fd12:3456:789a::1", "IP", "fd12:3456:789a::1"),
        ("ssh db-1.prod.internal", "HOST", "db-1.prod.internal"),
        ("+44 20 7946 0958", "PHONE", "+442079460958"),
        ("(212) 555-0187", "PHONE", "2125550187"),
        ("at 221 Baker Street, London", "ADDR", "221 Baker Street, London"),
    ],
)
def test_general_pii(text: str, kind: str, value: str) -> None:
    found = SignatureDetector(default_ruleset()).detect(normalize(text))
    assert (kind, value) in {(item.kind, item.value) for item in found}


@pytest.mark.parametrize("text", ["8.8.8.8", "172.32.0.1", "version 10.2", "a@b", "+1 23", "local"])
def test_public_and_partial_values_are_ignored(text: str) -> None:
    assert SignatureDetector(default_ruleset()).detect(normalize(text)) == []


def test_watchlist_matches_literals_and_patterns() -> None:
    detector = WatchlistDetector([WatchTerm("Project (X)"), WatchTerm(r"PRJ-\d+", is_regex=True)])
    found = detector.detect(normalize("project (x) and prj-42"))
    assert [(item.kind, item.value) for item in found] == [
        ("CUSTOM", "project (x)"),
        ("CUSTOM", "prj-42"),
    ]


@pytest.mark.parametrize("term", [WatchTerm("  "), WatchTerm("(", is_regex=True)])
def test_invalid_watchlist_terms_are_rejected(term: WatchTerm) -> None:
    with pytest.raises(ValueError, match="watchlist"):
        WatchlistDetector([term])


def test_watchlist_ignores_empty_matches_and_stops_slow_patterns() -> None:
    assert WatchlistDetector([WatchTerm("x*", is_regex=True)]).detect(normalize("abc")) == []
    slow = WatchlistDetector([WatchTerm(r"(a|aa)+$", is_regex=True)])
    with pytest.raises(TimeoutError):
        slow.detect(normalize("a" * 60 + "!"))
