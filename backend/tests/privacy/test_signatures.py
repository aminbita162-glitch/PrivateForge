"""Signature rules on synthetic secrets and on harmless lookalikes."""

import pytest

from app.services.privacy.detectors.signatures import SignatureDetector
from app.services.privacy.normalize import normalize
from app.services.privacy.ruleset import default_ruleset
from tests.privacy.samples import ALNUM, UPPER, secret_samples


def _values(text: str) -> set[str]:
    return {found.value for found in SignatureDetector(default_ruleset()).detect(normalize(text))}


@pytest.mark.parametrize("rule_id", sorted(secret_samples()))
@pytest.mark.parametrize(
    "template", ["{}", "use {} now", "\u06a9\u0644\u06cc\u062f{}\u0627\u0633\u062a"]
)
def test_each_signature_is_found(rule_id: str, template: str) -> None:
    secret = secret_samples()[rule_id]
    found = SignatureDetector(default_ruleset()).detect(normalize(template.format(secret)))
    assert (rule_id, secret) in {(item.detector, item.value) for item in found}


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("Authorization: Bearer abcdefghij", "abcdefghij"),
        ("bearer abc123def456", "abc123def456"),
        ("postgres://app:p@ss:w0rd@db:5432/x", "p@ss:w0rd"),
        ("redis://:hunter22@cache", "hunter22"),
        ('{"private_key": "line one 1234"}', "line one 1234"),
        ("DB_PASSWORD=correcthorse", "correcthorse"),
        ('password = "it\'s (fine) 1"', "it's (fine) 1"),
        ("password: Pa(ss)1.", "Pa(ss)1"),
        ("api_key='abcdef123'", "abcdef123"),
        ("client_secret => zz11yy22", "zz11yy22"),
        # Found by fuzzing: the first label must not hide the second one with its value.
        ("password: password: hunter22", "hunter22"),
        ("password:\npassword: hunter22", "hunter22"),
    ],
)
def test_contextual_signatures_return_only_the_value(text: str, value: str) -> None:
    assert value in _values(text)


@pytest.mark.parametrize(
    "text",
    [
        "password: str",
        "password = get_password()",
        "token = request.headers.token",
        "token = session_token",
        "max_tokens = 4096",
        "token_count: 1234",
        "PASSWORD_FILE=/run/x/pepper1",
        "password=${DB_PASSWORD}",
        '"password": "Enter your password"',
        "token: <your-token>",
        "the bearer of this letter",
        "ASIA PACIFIC",
        "https://example.org:8443/path",
        "task-force-with-a-very-long-name",
    ],
)
def test_harmless_text_is_ignored(text: str) -> None:
    assert _values(text) == set()


def test_grouped_and_lookalike_access_key_is_found() -> None:
    grouped = " ".join(UPPER[i : i + 4] for i in range(0, 16, 4))
    assert _values("AK" + "IA " + grouped)
    assert _values("\u0410K" + "lA" + UPPER)


def test_unterminated_key_block_is_covered() -> None:
    text = "-----BEGIN PRIV" + "ATE KEY-----\n" + ALNUM + "\n" + ALNUM
    assert _values(text) == {text}


def test_detection_repr_hides_the_value() -> None:
    found = SignatureDetector(default_ruleset()).detect(normalize("password: hunter22"))
    assert found
    assert "hunter22" not in repr(found)
