"""In-memory token buckets (C4 rate limits, Phase 6 D4) and the per-address middleware.

State belongs to the single backend process (DEV-5). Rules per client address are applied
by RateLimitMiddleware before routing; rules per user are applied by the session
dependency (app.api.deps), where the user is known. Paths of later phases are listed now,
so their routes are limited from the day they exist.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Final, Literal

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.client import client_ip
from app.core.clock import Clock
from app.core.errors import error_body, request_id_of

_WINDOW_S: Final = 60.0
#: Full buckets are dropped when the table grows past this size.
_PRUNE_AT: Final = 10_000


@dataclass(frozen=True)
class RateRule:
    """`per_minute` requests for one address or user, with a burst of the same size."""

    name: str
    pattern: re.Pattern[str]
    per_minute: int
    by: Literal["ip", "user"]


RATE_RULES: Final[tuple[RateRule, ...]] = (
    RateRule("login", re.compile(r"^/api/v1/auth/(?:login|recovery/use)$"), 5, "ip"),
    RateRule("login_totp", re.compile(r"^/api/v1/auth/login/totp$"), 5, "ip"),
    RateRule("messages", re.compile(r"^/api/v1/conversations/[^/]+/messages$"), 30, "user"),
    RateRule(
        "files",
        re.compile(r"^/api/v1/(?:files|documents|projects/[^/]+/import)$"),
        20,
        "user",
    ),
    RateRule("transcribe", re.compile(r"^/api/v1/voice/transcribe$"), 10, "user"),
)


class RateLimiter:
    """Token buckets keyed by rule and subject."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._buckets: dict[tuple[str, str], tuple[float, float]] = {}

    def retry_after(self, rule: RateRule, subject: str) -> int:
        """Take one token; 0 when allowed, else whole seconds until the next token."""
        now = self._clock.monotonic()
        if len(self._buckets) >= _PRUNE_AT:
            self._prune(now)
        key = (rule.name, subject)
        rate = rule.per_minute / _WINDOW_S
        tokens, updated = self._buckets.get(key, (float(rule.per_minute), now))
        tokens = min(float(rule.per_minute), tokens + (now - updated) * rate)
        if tokens < 1.0:
            self._buckets[key] = (tokens, now)
            return max(1, math.ceil((1.0 - tokens) / rate))
        self._buckets[key] = (tokens - 1.0, now)
        return 0

    def check(self, by: Literal["ip", "user"], method: str, path: str, subject: str) -> int:
        """Apply the matching POST rule; 0 when no rule matches or a token was free."""
        if method != "POST":
            return 0
        for rule in RATE_RULES:
            if rule.by == by and rule.pattern.match(path):
                return self.retry_after(rule, subject)
        return 0

    def _prune(self, now: float) -> None:
        """A bucket untouched for a whole window is full again."""
        for key, (_, updated) in list(self._buckets.items()):
            if now - updated >= _WINDOW_S:
                del self._buckets[key]


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, limiter: RateLimiter) -> None:
        self._app = app
        self._limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            request = Request(scope)
            seconds = self._limiter.check("ip", request.method, scope["path"], client_ip(request))
            if seconds:
                body = error_body("RATE_LIMITED", "Too Many Requests", request_id_of(request))
                headers = {"Retry-After": str(seconds)}
                await JSONResponse(body, status_code=429, headers=headers)(scope, receive, send)
                return
        await self._app(scope, receive, send)
