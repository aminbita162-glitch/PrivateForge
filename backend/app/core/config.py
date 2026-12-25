"""Settings (prefix PF_) with refusal of unsafe combinations at startup (B7, ADD-27)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator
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
    # Opt-in for the external provider; it is reachable only through the router (Phase 10).
    external_provider_enabled: bool = False
    # ADR-022: monthly cap in USD. 0 (default) refuses every priced request.
    monthly_budget_usd: Decimal = Field(default=Decimal(0), ge=0, le=100_000)
    egress_proxy_host: str = "egress-gateway:3128"
    egress_proxy_auth_file: Path = Path("/run/secrets/egress_proxy_auth")
    openai_api_key_file: Path = Path("/run/secrets/openai_api_key")
    # Local model server on net_llm (Phase 11); unset means that no local model is available.
    ollama_url: str | None = None
    # Voice services on net_voice (Phase 14); unset or not running means that voice is unavailable.
    stt_url: str | None = None
    tts_url: str | None = None
    # Who reads Persian text aloud (OD-5): the service, a local voice of the device, or nobody.
    persian_voice: Literal["server", "device", "off"] = "server"
    # Titles and summaries of older turns, local model first (Phase 11 D4).
    background_jobs: bool = False
    # Language model of the redactor (backend/Dockerfile); it is never downloaded.
    redactor_model: Path = Path("/opt/models/en_core_web_md")
    unlock_mode: Literal["attended", "unattended"] = "unattended"
    kek_keyfile: Path | None = None
    # Phase 5 (C3): attended unlock socket, KEK metadata (salt + Argon2 params),
    # and the test-only reduced Argon2 parameters that production refuses.
    unlock_socket: Path = Path("/run/pf/unlock.sock")
    kek_meta_file: Path | None = None
    kdf_test_params: bool = False
    # Install pepper (C1.5): keyed hashes of client addresses and account keys (C4).
    pepper_file: Path = Path("/run/secrets/pepper")
    # Database connection (C2, Phase 4): TLS verify-full via the internal CA.
    db_host: str = "postgres"
    db_port: int = 5432
    db_name: str = "pf"
    db_user: str = "pf_app"
    db_password_file: Path = Path("/run/secrets/db_password")
    db_ca_file: Path = Path("/certs/postgres/ca.pem")
    db_statement_timeout_ms: int = 5000
    # Phase 12 (C8): the q/ and c/ halves of the object vault share this root;
    # backend and worker mount the same volume.
    files_dir: Path = Path("/var/lib/pf/files")
    # Phase 12 (D4): OCR engine #2 of ADR-014. False forces OCR-TEXT-ONLY
    # mode: images are never sent, OCR text still reaches the conversation.
    ocr_second_engine: bool = True
    # Phase 12 (C8): ClamAV socket of the FULL profile; None (CORE) means the
    # sandbox-only scan plus the hash blocklist.
    clamd_socket: Path | None = None
    # Phase 12 (C8): SHA-256 values of files that are destroyed on sight, one per line.
    blocked_hashes_file: Path | None = None
    # Phase 12 (D2): the worker consumes the job queue (compose sets this);
    # without it the Phase 3 heartbeat loop runs.
    worker_queue: bool = False
    # Phase 13 (D1): embedding model of app.services.rag.embedding; None means that retrieval
    # uses words only. The files come from scripts/fetch_models.sh, never at run time (R-073).
    embedding_model: Literal["bge-m3-int8", "multilingual-e5-large-int8", "fake-1024"] | None = None
    embedding_dir: Path = Path("/opt/embedding")
    # Questions of the backend to the worker, on a tmpfs volume that only both of them mount.
    embedding_socket: Path = Path("/run/pf-embed/embed.sock")
    # Phase 13 (D7): files of temporary chats, on a tmpfs, and the way to the worker.
    temporary_dir: Path = Path("/run/pf/temporary")
    temporary_socket: Path = Path("/run/pf-embed/files.sock")
    # Phase 15 (D2): numbers of the worker, which has no port of its own, on the shared tmpfs.
    worker_metrics_file: Path = Path("/run/pf-embed/worker.prom")
    # Phase 15 (D3): result of scripts/alerts.sh, mounted read-only.
    alerts_file: Path = Path("/run/pf-alerts/state.json")
    # Phase 13 (D2): hard limit of the lexical index in the backend, see ADR-029.
    lexical_max_mb: int = Field(default=512, ge=1, le=2048)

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
    if production and settings.embedding_model == "fake-1024":
        reasons.append("PRODUCTION_WITH_FAKE_EMBEDDINGS")
    if settings.cors_enabled:
        reasons.append("CORS_ENABLED")
    if not settings.cookie_secure and settings.env != "test":
        reasons.append("COOKIE_INSECURE")
    if settings.openai_store:
        reasons.append("OPENAI_STORE_NOT_FALSE")
    if production and settings.unlock_mode == "unattended" and settings.kek_keyfile is None:
        reasons.append("MISSING_KEK")
    if settings.unlock_mode == "attended" and settings.kek_meta_file is None:
        reasons.append("MISSING_KEK_META")
    if production and settings.kdf_test_params:
        reasons.append("PRODUCTION_WITH_TEST_KDF_PARAMS")
    return reasons
