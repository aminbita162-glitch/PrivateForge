"""Layer L1: signature rules from the rules files."""

from collections.abc import Iterable

import regex

from app.services.privacy.detectors.base import Detection, is_secret_value, trim_value
from app.services.privacy.detectors.rules import Finding, run_rules, value_span
from app.services.privacy.normalize import NormalizedText
from app.services.privacy.ruleset import RuleSet

_MIN_PHONE_DIGITS = 9
_MAX_PHONE_DIGITS = 15


def check_assigned_value(match: regex.Match[str]) -> Iterable[Finding]:
    """Keep literal values, drop code expressions and labels."""
    start, end = value_span(match)
    quoted = match.group("quote") is not None
    value = match.string[start:end] if quoted else trim_value(match.string[start:end])
    if is_secret_value(value, quoted=quoted):
        yield start, start + len(value), None


def check_phone(match: regex.Match[str]) -> Iterable[Finding]:
    """Keep numbers of a plausible length; the canonical value has no separators."""
    start, end = value_span(match)
    raw = match.string[start:end]
    digits = "".join(char for char in raw if char.isdigit())
    if _MIN_PHONE_DIGITS <= len(digits) <= _MAX_PHONE_DIGITS:
        yield start, end, ("+" if raw.startswith("+") else "") + digits


class SignatureDetector:
    """Run every signature rule."""

    def __init__(self, ruleset: RuleSet) -> None:
        self._rules = ruleset.of_layer("signature")

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return all rule matches; a slow match raises TimeoutError."""
        checks = {"assigned_value": check_assigned_value, "phone": check_phone}
        return list(run_rules(self._rules, checks, view))
