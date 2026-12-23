"""ReDoS gate: every rule finishes in bounded time on pathological inputs."""

import time

import pytest

from app.services.privacy.ruleset import CompiledRule, default_ruleset
from tests.privacy.samples import secret_samples

_SIZE = 50_000
_LIMIT_SECONDS = 2.0

_UNITS = [
    "a", "A", "0", " ", "-", "_", ".", "/", ":", "@", "\\", "\n", "((", "[{",
    "a.", "a-", "a:", "a@", "://", "a://", "a://b:", "a://b:c@", "eyJ", "eyJaaaaa.",
    "sk-", "sk-a", "AKIA ", "bearer ", "authorization: ", "password=", "password='", 'token="',
    "token: ", '"private_key": "', "-----BEGIN ", "-----BEGIN PRIVATE KEY-----", "-----END ",
    "\u06f1", "\u0633", "1 ", "1-",
]  # fmt: skip


@pytest.mark.parametrize("item", default_ruleset().rules, ids=lambda item: item.rule.id)
def test_rule_is_linear_enough(item: CompiledRule) -> None:
    inputs = [unit * (_SIZE // len(unit)) for unit in _UNITS]
    inputs += [secret[:-1] * (_SIZE // len(secret)) + "!" for secret in secret_samples().values()]
    for text in inputs:
        started = time.perf_counter()
        for _ in item.pattern.finditer(text, timeout=_LIMIT_SECONDS):
            pass
        elapsed = time.perf_counter() - started
        assert elapsed < _LIMIT_SECONDS, f"{item.rule.id} is slow on {text[:20]!r}"
