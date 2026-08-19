"""Typed application settings loaded from the environment.

Every tunable in the platform is declared here -- no module reads `os.environ`
directly. Defaults are chosen so that a fresh clone runs with zero configuration
(SQLite + in-memory graph + offline LLM); production overrides arrive via
environment variables or `.env`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent


class Settings(BaseSettings):
    """Runtime configuration for the EXL Change Intelligence Platform."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # -- Application ------------------------------------------------------- #
    app_name: str = "EXL Change Intelligence Platform"
    app_version: str = "1.0.0"
    environment: Literal["local", "development", "staging", "production"] = "local"
    debug: bool = True
    api_v1_prefix: str = "/api"
    log_level: str = "INFO"

    # -- Networking -------------------------------------------------------- #
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "http://localhost:4173",
        ]
    )

    # -- Persistence ------------------------------------------------------- #
    database_url: str = Field(
        default_factory=lambda: f"sqlite:///{(PROJECT_ROOT / 'seed' / 'exl_cip.db').as_posix()}",
        description="SQLAlchemy URL. Postgres in production, SQLite for local demo.",
    )
    db_echo: bool = False

    # -- Graph store ------------------------------------------------------- #
    graph_backend: Literal["memory", "neo4j"] = "memory"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "exl_password"
    neo4j_database: str = "neo4j"

    # -- LLM --------------------------------------------------------------- #
    llm_provider: Literal["offline", "openai", "azure_openai", "anthropic"] = "offline"
    llm_model: str = "gpt-4.1"
    llm_temperature: float = 0.1
    llm_max_tokens: int = 2000
    llm_timeout_seconds: int = 60
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    azure_openai_endpoint: str | None = None
    azure_openai_api_key: str | None = None
    azure_openai_deployment: str | None = None
    azure_openai_api_version: str = "2024-10-21"
    anthropic_api_key: str | None = None

    # -- Security ---------------------------------------------------------- #
    jwt_secret_key: str = "exl-change-intelligence-dev-secret-change-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 8 * 60
    refresh_token_expire_days: int = 30
    enable_https_redirect: bool = False
    seed_demo_users: bool = True

    # -- Rate limiting ------------------------------------------------------ #
    enable_rate_limiting: bool = True
    rate_limit_requests_per_minute: int = 60
    rate_limit_burst: int = 120

    # -- Caching & Redis --------------------------------------------------- #
    redis_url: str | None = None
    enable_response_caching: bool = True
    cache_ttl_seconds: int = 300

    # -- Risk engine tuning ------------------------------------------------ #
    risk_weight_breaking_changes: float = 0.28
    risk_weight_asset_blast_radius: float = 0.20
    risk_weight_criticality: float = 0.22
    risk_weight_ml_models: float = 0.12
    risk_weight_data_contracts: float = 0.10
    risk_weight_pii: float = 0.08
    risk_reject_threshold: float = 85.0
    risk_approval_threshold: float = 55.0

    # -- Migration defaults ------------------------------------------------ #
    default_deprecation_window_days: int = 30
    default_backfill_batch_size: int = 50_000

    # -- Paths -------------------------------------------------------------- #
    metadata_dir: Path = PROJECT_ROOT / "metadata"
    seed_data_dir: Path = PROJECT_ROOT / "seed" / "data"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def llm_enabled(self) -> bool:
        """True when a real model provider is configured and reachable."""
        if self.llm_provider == "openai":
            return bool(self.openai_api_key)
        if self.llm_provider == "azure_openai":
            return bool(self.azure_openai_api_key and self.azure_openai_endpoint)
        if self.llm_provider == "anthropic":
            return bool(self.anthropic_api_key)
        return False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()


settings = get_settings()
