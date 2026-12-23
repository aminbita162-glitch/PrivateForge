"""Router policy (C7): which kind of provider may answer, as a decision object.

The decision is the capability for an external provider: ProviderRegistry.external() accepts
nothing else and checks it again. LOCAL_ONLY always becomes LOCAL, before any payload exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

from app.core.errors import ApiError

LOCAL_ONLY: Final = "LOCAL_ONLY"
#: Sensitivities from the least to the most restrictive.
LEVELS: Final = ("PUBLIC", "SENSITIVE", LOCAL_ONLY)


class Target(StrEnum):
    LOCAL = "local"
    MOCK = "mock"
    OPENAI = "openai"


class PolicyViolationError(ApiError):
    """A request reached a place its sensitivity forbids: refused, never repaired."""

    def __init__(self) -> None:
        super().__init__(503, "POLICY_VIOLATION", details={"hint": LOCAL_ONLY})


class NeedsApprovalError(ApiError):
    """Something in the payload has no valid approval (missing, expired, used, other hash)."""

    def __init__(self) -> None:
        super().__init__(409, "APPROVAL_REQUIRED")


@dataclass(frozen=True)
class RoutingDecision:
    target: Target
    sensitivity: str

    @property
    def external(self) -> bool:
        """Whether the text leaves this process; the mock counts, so tests cover the path."""
        return self.target is not Target.LOCAL


def level(sensitivity: str) -> int:
    """Rank of a sensitivity; an unknown one is a violation."""
    if sensitivity not in LEVELS:
        raise PolicyViolationError
    return LEVELS.index(sensitivity)


def effective(sensitivity: str, *, findings: bool) -> str:
    """PUBLIC text with findings is handled as SENSITIVE (C7: classifier inconsistency)."""
    rank = level(sensitivity)
    return LEVELS[max(rank, 1)] if findings else LEVELS[rank]


def route(
    provider: str, sensitivity: str, mode: Literal["openai", "mock"], *, external_enabled: bool
) -> RoutingDecision:
    """Decide for a profile and a conversation; 503 when nothing is allowed."""
    level(sensitivity)
    if sensitivity == LOCAL_ONLY or provider == "local":
        return RoutingDecision(Target.LOCAL, sensitivity)
    if provider != "openai":
        raise PolicyViolationError
    if mode == "mock":
        return RoutingDecision(Target.MOCK, sensitivity)
    if not external_enabled:
        raise ApiError(503, "EXTERNAL_PROVIDER_DISABLED")
    return RoutingDecision(Target.OPENAI, sensitivity)
