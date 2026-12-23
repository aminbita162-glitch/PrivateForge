"""Shared runner for the regex rules of every layer."""

from collections.abc import Callable, Iterable, Iterator, Mapping

import regex

from app.services.privacy.detectors.base import MATCH_TIMEOUT_SECONDS, Detection, SpanClass
from app.services.privacy.normalize import NormalizedText
from app.services.privacy.ruleset import CompiledRule

type Finding = tuple[int, int, str | None]
type Check = Callable[[regex.Match[str]], Iterable[Finding]]


def value_span(match: regex.Match[str]) -> tuple[int, int]:
    """Return the span of the value group, or of the whole match."""
    if "value" in match.re.groupindex:
        return match.span("value")
    return match.span()


def _plain(match: regex.Match[str]) -> Iterable[Finding]:
    start, end = value_span(match)
    return ((start, end, None),)


def _view_text(view: NormalizedText, item: CompiledRule) -> str:
    views = {"text": view.text, "skeleton": view.skeleton, "numeric": view.numeric}
    return views[item.rule.view]


def run_rules(
    rules: Iterable[CompiledRule], checks: Mapping[str, Check], view: NormalizedText
) -> Iterator[Detection]:
    """Yield the checked findings of the rules; a slow match raises TimeoutError."""
    for item in rules:
        check = _plain if item.rule.check is None else checks[item.rule.check]
        text = _view_text(view, item)
        for match in item.pattern.finditer(text, timeout=MATCH_TIMEOUT_SECONDS):
            for start, end, canonical in check(match):
                yield Detection(
                    start=start,
                    end=end,
                    kind=item.rule.kind,
                    span_class=SpanClass(item.rule.span_class),
                    detector=item.rule.id,
                    value=view.text[start:end] if canonical is None else canonical,
                )
