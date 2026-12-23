"""Layer L1: signature rules from the rules files."""

import regex

from app.services.privacy.detectors.base import (
    MATCH_TIMEOUT_SECONDS,
    Detection,
    SpanClass,
    is_secret_value,
    trim_value,
)
from app.services.privacy.normalize import NormalizedText
from app.services.privacy.ruleset import CompiledRule, RuleSet


def _span(item: CompiledRule, match: regex.Match[str]) -> tuple[int, int] | None:
    groups = item.pattern.groupindex
    start, end = match.span("value") if "value" in groups else match.span()
    if item.rule.check is None:
        return start, end
    quoted = match.group("quote") is not None
    value = match.string[start:end]
    if not quoted:
        value = trim_value(value)
    if not is_secret_value(value, quoted=quoted):
        return None
    return start, start + len(value)


class SignatureDetector:
    """Run every signature rule over the skeleton view."""

    def __init__(self, ruleset: RuleSet) -> None:
        self._rules = ruleset.rules

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return all rule matches; a slow match raises TimeoutError."""
        found: list[Detection] = []
        for item in self._rules:
            matches = item.pattern.finditer(view.skeleton, timeout=MATCH_TIMEOUT_SECONDS)
            for match in matches:
                span = _span(item, match)
                if span is None:
                    continue
                start, end = span
                found.append(
                    Detection(
                        start=start,
                        end=end,
                        kind=item.rule.kind,
                        span_class=SpanClass(item.rule.span_class),
                        detector=item.rule.id,
                        value=view.text[start:end],
                    )
                )
        return found
