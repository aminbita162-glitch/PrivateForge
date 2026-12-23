"""G04, G05: three levels, fail-closed, and no external provider for LOCAL_ONLY."""

from __future__ import annotations

import uuid
from typing import Literal, NoReturn

import pytest

from app.core.config import Settings
from app.core.errors import ApiError
from app.services.providers.base import Provider
from app.services.providers.local import LocalProvider
from app.services.providers.registry import ModelProfile, ProviderRegistry
from app.services.router.policy import (
    PolicyViolationError,
    RoutingDecision,
    Target,
    effective,
    route,
)

FAST = ModelProfile(uuid.UUID(int=1), "Fast", "openai")
LOCAL = ModelProfile(uuid.UUID(int=2), "Local", "local")


def tripwire() -> NoReturn:
    pytest.fail("the external provider was constructed")


def openai_registry(factory: type[LocalProvider] | None = None) -> ProviderRegistry:
    """Mode openai with the switch on; model_construct skips the environment rules."""
    settings = Settings.model_construct(provider_mode="openai", external_provider_enabled=True)
    return ProviderRegistry(settings, openai_factory=factory or tripwire)


@pytest.mark.parametrize("mode", ["openai", "mock"])
@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("provider", ["openai", "local", "other"])
def test_local_only_is_always_local(
    mode: Literal["openai", "mock"], provider: str, *, enabled: bool
) -> None:
    decision = route(provider, "LOCAL_ONLY", mode, external_enabled=enabled)
    assert decision == RoutingDecision(Target.LOCAL, "LOCAL_ONLY")
    assert not decision.external


def test_local_only_never_constructs_the_external_provider() -> None:
    registry = openai_registry()
    assert registry.decide(FAST, "LOCAL_ONLY").target is Target.LOCAL
    assert registry.decide(LOCAL, "PUBLIC").target is Target.LOCAL
    assert isinstance(registry.local(), LocalProvider)


@pytest.mark.parametrize(
    "forged",
    [
        RoutingDecision(Target.OPENAI, "LOCAL_ONLY"),
        RoutingDecision(Target.MOCK, "LOCAL_ONLY"),
        RoutingDecision(Target.LOCAL, "PUBLIC"),
        RoutingDecision(Target.OPENAI, "unknown"),
    ],
)
def test_the_factory_refuses_what_a_router_bug_would_let_through(forged: RoutingDecision) -> None:
    with pytest.raises(PolicyViolationError):
        openai_registry().external(forged)


def test_one_provider_object_for_permitted_requests() -> None:
    built: list[Provider] = []

    class Counted(LocalProvider):
        def __init__(self) -> None:
            built.append(self)

    registry = openai_registry(Counted)
    assert built == []
    for sensitivity in ("PUBLIC", "SENSITIVE"):
        decision = registry.decide(FAST, sensitivity)
        assert decision == RoutingDecision(Target.OPENAI, sensitivity)
        assert registry.external(decision) is built[0]
    assert len(built) == 1


def test_the_external_provider_is_off_by_default() -> None:
    registry = ProviderRegistry(Settings(env="test", provider_mode="openai"))
    with pytest.raises(ApiError) as caught:
        registry.decide(FAST, "PUBLIC")
    assert (caught.value.status_code, caught.value.code) == (503, "EXTERNAL_PROVIDER_DISABLED")
    with pytest.raises(ApiError) as caught:
        registry.external(RoutingDecision(Target.OPENAI, "PUBLIC"))
    assert caught.value.code == "EXTERNAL_PROVIDER_DISABLED"


def test_mock_mode_uses_the_same_path() -> None:
    registry = ProviderRegistry(Settings(env="test"))
    assert registry.external(registry.decide(FAST, "SENSITIVE")) is registry.mock


def test_unknown_values_are_violations() -> None:
    for provider, sensitivity in (("openai", "unknown"), ("other", "PUBLIC")):
        with pytest.raises(PolicyViolationError):
            route(provider, sensitivity, "mock", external_enabled=True)


def test_findings_in_public_text_raise_it_to_sensitive() -> None:
    assert effective("PUBLIC", findings=True) == "SENSITIVE"
    assert effective("PUBLIC", findings=False) == "PUBLIC"
    assert effective("SENSITIVE", findings=False) == "SENSITIVE"
    assert effective("LOCAL_ONLY", findings=True) == "LOCAL_ONLY"
