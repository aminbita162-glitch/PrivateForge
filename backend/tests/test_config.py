from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings, unsafe_reasons
from app.main import create_app

PROD_OPENAI: dict[str, object] = {
    "env": "production",
    "provider_mode": "openai",
    "kek_keyfile": Path("/run/k"),
}


def test_defaults_are_safe_for_development() -> None:
    settings = Settings()
    assert settings.env == "development"
    assert settings.provider_mode == "mock"
    assert settings.openai_store is False
    assert settings.cookie_secure is True
    assert unsafe_reasons(settings) == []


def test_minimal_safe_production() -> None:
    settings = Settings(env="production", provider_mode="openai", kek_keyfile=Path("/run/k"))
    assert unsafe_reasons(settings) == []


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"env": "production", "kek_keyfile": Path("/run/k")}, "PRODUCTION_WITH_MOCK_PROVIDER"),
        ({**PROD_OPENAI, "debug": True}, "PRODUCTION_WITH_DEBUG"),
        ({"cors_enabled": True}, "CORS_ENABLED"),
        ({"cookie_secure": False}, "COOKIE_INSECURE"),
        ({**PROD_OPENAI, "cookie_secure": False}, "COOKIE_INSECURE"),
        ({"openai_store": True}, "OPENAI_STORE_NOT_FALSE"),
        ({"env": "production", "provider_mode": "openai"}, "MISSING_KEK"),
        (
            {"env": "production", "embedding_model": "fake-1024", "kek_keyfile": Path("/run/k")},
            "PRODUCTION_WITH_FAKE_EMBEDDINGS",
        ),
    ],
)
def test_unsafe_combinations_are_refused(overrides: dict[str, object], reason: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings.model_validate(overrides)
    assert reason in str(excinfo.value)


def test_the_external_provider_is_an_explicit_choice() -> None:
    assert Settings().external_provider_enabled is False
    assert unsafe_reasons(Settings(external_provider_enabled=True)) == []


def test_attended_production_needs_no_keyfile() -> None:
    settings = Settings(
        env="production",
        provider_mode="openai",
        unlock_mode="attended",
        kek_meta_file=Path("run/kek.meta"),
    )
    assert unsafe_reasons(settings) == []


def test_attended_mode_requires_a_meta_file() -> None:
    """Without PF_KEK_META_FILE there is no salt to derive the KEK from."""
    with pytest.raises(ValidationError, match="MISSING_KEK_META"):
        Settings(env="test", unlock_mode="attended")


def test_production_refuses_reduced_kdf_parameters() -> None:
    with pytest.raises(ValidationError, match="PRODUCTION_WITH_TEST_KDF_PARAMS"):
        Settings(
            env="production",
            provider_mode="openai",
            kek_keyfile=Path("/run/k"),
            kdf_test_params=True,
        )


def test_test_env_allows_reduced_kdf_parameters() -> None:
    settings = Settings(env="test", kdf_test_params=True)
    assert unsafe_reasons(settings) == []


def test_insecure_cookie_allowed_only_in_test_env() -> None:
    assert unsafe_reasons(Settings(env="test", cookie_secure=False)) == []


def test_environment_variables_are_read_with_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PF_ENV", "test")
    monkeypatch.setenv("PF_PROVIDER_MODE", "openai")
    settings = Settings()
    assert settings.env == "test"
    assert settings.provider_mode == "openai"


def test_startup_refuses_unsafe_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PF_ENV", "production")
    monkeypatch.setenv("PF_PROVIDER_MODE", "mock")
    with pytest.raises(ValidationError, match="PRODUCTION_WITH_MOCK_PROVIDER"):
        create_app()


def test_unknown_fields_are_forbidden() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"not_a_setting": True})


def test_settings_are_immutable() -> None:
    settings = Settings()
    attribute = "debug"
    with pytest.raises(ValidationError):
        setattr(settings, attribute, True)
