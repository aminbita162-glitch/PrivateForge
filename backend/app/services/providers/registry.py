"""Model profiles (C2 model_profiles, B7) and the providers that serve them.

Only the owner sets model ids and prices (OD-10), through `pfctl models`. Prices are USD per
token, the unit of the C6 estimate.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_UP, Decimal
from typing import Any, Final, Protocol, cast

from app.core.config import Settings
from app.core.errors import ApiError
from app.services.audit import AuditEvent
from app.services.providers.base import ApiFlavor, Provider
from app.services.providers.local import LocalProvider
from app.services.providers.mock import MockProvider
from app.services.router.policy import (
    LOCAL_ONLY,
    PolicyViolationError,
    RoutingDecision,
    Target,
    level,
    route,
)

UNSET: Final = "UNSET"
DEFAULT_PROFILE: Final = "Fast"
MICRO: Final = Decimal("0.000001")
#: Decimal places of model_profiles.price_in and price_out.
PRICE_PLACES: Final = 8
MAX_PRICE: Final = Decimal(1)
MAX_CONTEXT: Final = 10_000_000
_MODEL_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_FLAVORS: Final = ("responses", "chat_completions")


@dataclass(frozen=True)
class ModelProfile:
    id: uuid.UUID
    display_name: str
    provider: str
    api_flavor: str | None = None
    model_id: str = UNSET
    #: {"max_output_tokens": int, "reasoning": bool}
    params: Mapping[str, Any] = field(default_factory=dict)
    supports_vision: bool | None = None
    context_window: int | None = None
    price_in: Decimal | None = None
    price_out: Decimal | None = None
    is_enabled: bool = False
    sort_order: int | None = None

    @property
    def max_output_tokens(self) -> int:
        value = self.params.get("max_output_tokens")
        return value if isinstance(value, int) else 0

    @property
    def reasoning(self) -> bool:
        return self.params.get("reasoning") is True

    @property
    def flavor(self) -> ApiFlavor:
        """Responses API unless the profile says otherwise (ADR-004)."""
        return cast("ApiFlavor", self.api_flavor or "responses")

    def cost(self, tokens_in: int, tokens_out: int) -> Decimal:
        """USD, rounded up to the six places of the ledger; local models cost nothing."""
        if self.provider == "local":
            return Decimal(0)
        exact = tokens_in * (self.price_in or Decimal(0)) + tokens_out * (
            self.price_out or Decimal(0)
        )
        return exact.quantize(MICRO, rounding=ROUND_UP)


def _price_problem(name: str, price: Decimal | None) -> str | None:
    if price is None:
        return f"{name} is not set"
    if not price.is_finite() or not 0 < price <= MAX_PRICE:
        return f"{name} must be above 0 and at most {MAX_PRICE} USD per token"
    if price != round(price, PRICE_PLACES):
        return f"{name} has more than {PRICE_PLACES} decimal places; round it up"
    return None


def enable_problems(profile: ModelProfile) -> list[str]:
    """Why a profile cannot be enabled (empty list = complete and valid)."""
    problems: list[str] = []
    if profile.model_id == UNSET or not _MODEL_ID.fullmatch(profile.model_id):
        problems.append("model id is not set or not valid")
    window = profile.context_window
    if window is None or not 0 < window <= MAX_CONTEXT:
        problems.append("context window is not set or not valid")
    elif not 0 < profile.max_output_tokens <= window // 2:
        problems.append("max output tokens must be between 1 and half of the context window")
    if profile.provider == "openai":
        if profile.api_flavor not in _FLAVORS:
            problems.append("api flavor is not set")
        for name, price in (("price in", profile.price_in), ("price out", profile.price_out)):
            problem = _price_problem(name, price)
            if problem is not None:
                problems.append(problem)
    return problems


def default_profile(profiles: Sequence[ModelProfile]) -> ModelProfile | None:
    """The profile of a conversation that names none: Fast, or the local one while Fast is off."""
    fast = next((item for item in profiles if item.display_name == DEFAULT_PROFILE), None)
    if fast is None or fast.is_enabled:
        return fast
    return next((item for item in profiles if item.provider == "local" and item.is_enabled), fast)


class ProfileStore(Protocol):
    async def list(self) -> list[ModelProfile]: ...

    async def get(self, profile_id: uuid.UUID) -> ModelProfile | None: ...

    async def save(self, profile: ModelProfile, event: AuditEvent) -> None:
        """Update the row and append the audit event in one transaction."""
        ...


class ProviderRegistry:
    """Hands out providers; an external one only for a decision of route() (capability).

    The OpenAI provider object is built on its first permitted use, so a LOCAL_ONLY request
    never constructs or receives one.
    """

    def __init__(
        self,
        settings: Settings,
        mock: MockProvider | None = None,
        openai_factory: Callable[[], Provider] | None = None,
    ) -> None:
        self._mode = settings.provider_mode
        self._external_enabled = settings.external_provider_enabled
        self.mock = mock
        if self._mode == "mock" and mock is None:
            self.mock = MockProvider(settings.env)
        self._local = LocalProvider(settings.ollama_url)
        self._openai_factory = openai_factory
        self._openai: Provider | None = None

    def decide(self, profile: ModelProfile, sensitivity: str) -> RoutingDecision:
        return route(
            profile.provider, sensitivity, self._mode, external_enabled=self._external_enabled
        )

    def local(self) -> LocalProvider:
        return self._local

    def external(self, decision: RoutingDecision) -> Provider:
        """The second check of the policy: independent of how the decision was made."""
        if not decision.external or level(decision.sensitivity) >= level(LOCAL_ONLY):
            raise PolicyViolationError
        if decision.target is Target.MOCK:
            if self.mock is None:
                raise PolicyViolationError
            return self.mock
        if not self._external_enabled or self._openai_factory is None:
            raise ApiError(503, "EXTERNAL_PROVIDER_DISABLED")
        if self._openai is None:
            self._openai = self._openai_factory()
        return self._openai
