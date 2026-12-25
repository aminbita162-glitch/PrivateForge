"""What the backend counts (Phase 15 D2). Labels take fixed values only (app.core.metrics)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from app.core.metrics import Counter, Histogram, Registry
from app.services.privacy.ruleset import default_ruleset
from app.services.providers.base import ErrorCode
from app.services.router.policy import Target

#: Kinds that no rule file names: language model, entropy check and watchlist.
_OTHER_KINDS: Final = ("PERSON", "high_entropy", "CUSTOM")
OK: Final = "ok"
CANCELLED: Final = "cancelled"


@dataclass(frozen=True)
class Answer:
    """One finished answer: numbers only."""

    provider: str
    outcome: str
    seconds: float
    tokens_in: int
    tokens_out: int
    cost_usd: float
    redactions: Mapping[str, int]


class AppMetrics:
    def __init__(self) -> None:
        self.registry = Registry()
        add = self.registry.add
        providers = {"provider": [target.value for target in Target]}
        kinds = {item.rule.kind for item in default_ruleset().rules} | {*_OTHER_KINDS}
        self.requests = add(
            Counter(
                "pf_http_requests_total",
                "Requests by route template and status class.",
                {"route": (), "status": ("2xx", "3xx", "4xx", "5xx")},
            )
        )
        self.overhead = add(
            Histogram(
                "pf_platform_overhead_seconds",
                "From the request to the call of the provider, without a wait for an approval.",
            )
        )
        self.first_token = add(
            Histogram(
                "pf_provider_first_token_seconds", "Call of the provider to first text.", providers
            )
        )
        self.last_token = add(
            Histogram(
                "pf_provider_last_token_seconds", "Call of the provider to the end.", providers
            )
        )
        self.answers = add(
            Counter(
                "pf_provider_answers_total",
                "Answers by outcome: ok, cancelled or an error code.",
                {**providers, "outcome": (OK, CANCELLED, *(code.value for code in ErrorCode))},
            )
        )
        self.tokens = add(
            Counter(
                "pf_tokens_total", "Tokens by direction.", {**providers, "direction": ("in", "out")}
            )
        )
        self.cost = add(Counter("pf_cost_usd_total", "Cost of the answers in USD.", providers))
        self.redactions = add(
            Counter("pf_redactions_total", "Replaced values by kind.", {"kind": sorted(kinds)})
        )
        self.redacted = add(
            Counter("pf_redacted_answers_total", "Answers whose request had a replaced value.")
        )

    def request(self, route: str, status: int) -> None:
        self.requests.inc(route=route, status=f"{status // 100}xx")

    def answer(self, answer: Answer) -> None:
        provider = answer.provider
        self.answers.inc(provider=provider, outcome=answer.outcome)
        self.last_token.observe(answer.seconds, provider=provider)
        self.tokens.inc(answer.tokens_in, provider=provider, direction="in")
        self.tokens.inc(answer.tokens_out, provider=provider, direction="out")
        self.cost.inc(answer.cost_usd, provider=provider)
        for kind, count in answer.redactions.items():
            self.redactions.inc(count, kind=kind)
        if answer.redactions:
            self.redacted.inc()
