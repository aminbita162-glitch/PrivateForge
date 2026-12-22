"""Router skeleton (G04 part, Phase 7): fail-closed choice of the provider kind.

The privacy gateway arrives in Phase 10. Until then no rule returns the external provider,
whatever the settings say.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from app.core.errors import ApiError


class Target(StrEnum):
    LOCAL = "local"
    MOCK = "mock"


def route(provider: str, sensitivity: str, mode: Literal["openai", "mock"]) -> Target:
    """The provider kind for a profile and a conversation; 503 when nothing is allowed."""
    if provider == "local":
        return Target.LOCAL
    if sensitivity not in ("PUBLIC", "SENSITIVE"):
        raise ApiError(503, "LOCAL_ONLY_REFUSED")
    if mode == "mock":
        return Target.MOCK
    raise ApiError(503, "EXTERNAL_PROVIDER_DISABLED")
