"""Settings (prefix PF_) with refusal of unsafe combinations at startup (B7, ADD-27)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]


class UnsafeSettingsError(ValueError):
    """Raised when the configuration is unsafe; carries only rule codes, never values."""


class Settings(BaseSettings):
    """Process configuration read from PF_* environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="PF_",
        extra="forbid",
        frozen=True,
        case_sensitive=False,
    )

    env: Environment = "development"
    debug: bool = False
    provider_mode: Literal["openai", "mock"] = "mock"
    cors_enabled: bool = False
    cookie_secure: bool = True
    openai_store: bool = False
    unlock_mode: Literal["attended", "unattended"] = "unattended"
    kek_keyfile: Path | None = None

    @model_validator(mode="after")
    def _refuse_unsafe_combinations(self) -> Self:
        problems = unsafe_reasons(self)
        if problems:
            raise UnsafeSettingsError("unsafe settings refused: " + ", ".join(problems))
        return self


def unsafe_reasons(settings: Settings) -> list[str]:
    """Return the codes of every violated safety rule (empty list = safe)."""
    reasons: list[str] = []
    production = settings.env == "production"
    if production and settings.provider_mode == "mock":
        reasons.append("PRODUCTION_WITH_MOCK_PROVIDER")
    if production and settings.debug:
        reasons.append("PRODUCTION_WITH_DEBUG")
    if settings.cors_enabled:
        reasons.append("CORS_ENABLED")
    if not settings.cookie_secure and settings.env != "test":
        reasons.append("COOKIE_INSECURE")
    if settings.openai_store:
        reasons.append("OPENAI_STORE_NOT_FALSE")
    if production and settings.unlock_mode == "unattended" and settings.kek_keyfile is None:
        reasons.append("MISSING_KEK")
    return reasons
