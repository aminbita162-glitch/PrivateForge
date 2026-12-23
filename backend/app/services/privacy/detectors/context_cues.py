"""Layer L5: the value after a cue such as "password is" is a secret."""

from collections.abc import Iterable

import regex

from app.services.privacy.detectors.base import Detection, is_secret_value, trim_value
from app.services.privacy.detectors.rules import Finding, run_rules, value_span
from app.services.privacy.normalize import NormalizedText
from app.services.privacy.ruleset import RuleSet


def check_cue_value(match: regex.Match[str]) -> Iterable[Finding]:
    """Prose follows cues too, so an unquoted value needs a digit or a symbol."""
    start, end = value_span(match)
    quoted = match.group("quote") is not None
    value = trim_value(match.string[start:end]).rstrip("\u00bb")
    if not quoted and value.replace("-", "").isalpha():
        return
    if is_secret_value(value, quoted=quoted):
        yield start, start + len(value), None


class ContextCueDetector:
    """Run the cue rules."""

    def __init__(self, ruleset: RuleSet) -> None:
        self._rules = ruleset.of_layer("cue")

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return the values that follow a cue."""
        return list(run_rules(self._rules, {"cue_value": check_cue_value}, view))
