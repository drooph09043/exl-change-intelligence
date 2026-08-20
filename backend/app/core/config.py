"""Typed application settings loaded from the environment.

Every tunable in the platform is declared here -- no module reads `os.environ`
directly. Defaults are chosen so that a fresh clone runs with zero configuration
(SQLite + in-memory graph + offline LLM); production overrides arrive via
environment variables or `.env`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent

#: Environments that must never run on development defaults. `local` and
#: `development` keep the zero-configuration behaviour the quickstart relies on.
HARDENED_ENVIRONMENTS: frozenset[str] = frozenset({"staging", "production"})

#: The shipped development values. Booting a hardened environment on any of
#: these is a deployment mistake, not a preference, so it fails fast.
DEV_JWT_SECRET = "exl-change-intelligence-dev-secret-change-in-production"
DEV_NEO4J_PASSWORD = "exl_password"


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
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "http://localhost:4173",
        ]
    )

    #: Host headers accepted in deployed environments. Empty means accept any,
    #: which is the right default for a container behind a load balancer that
    #: already validates the host.
    allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)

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
    seed_demo_users: bool = True

    # -- Risk engine tuning ------------------------------------------------ #
    risk_weight_breaking_changes: float = 0.28
    risk_weight_asset_blast_radius: float = 0.20
    risk_weight_criticality: float = 0.22
    risk_weight_ml_models: float = 0.12
    risk_weight_data_contracts: float = 0.10
    risk_weight_pii: float = 0.08
    #: Risk score above which the pipeline takes its deep branch: an extra
    #: investigation pass and a critique of the explanation. Deliberately a
    #: threshold rather than a model decision -- routing on a number the risk
    #: engine already computed is reproducible, testable and free, and dressing
    #: an if-statement up as intelligence would be exactly the pretence this
    #: platform argues against.
    deep_analysis_threshold: float = 70.0
    risk_reject_threshold: float = 85.0
    risk_approval_threshold: float = 55.0

    # -- Migration defaults ------------------------------------------------ #
    default_deprecation_window_days: int = 30
    default_backfill_batch_size: int = 50_000

    # -- Paths -------------------------------------------------------------- #
    metadata_dir: Path = PROJECT_ROOT / "metadata"
    seed_data_dir: Path = PROJECT_ROOT / "seed" / "data"

    @field_validator("cors_origins", "allowed_hosts", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """Accept a comma-separated string or a JSON array.

        Both fields are annotated `NoDecode` so that pydantic-settings hands
        the raw environment string here instead of trying to JSON-decode it
        first. Without that, the comma-separated form documented in
        `.env.example` raised a SettingsError before this validator ever ran,
        and following the project's own setup instructions stopped the app
        from starting.
        """
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                import json

                try:
                    return json.loads(text)
                except ValueError:
                    pass
            return [item.strip() for item in text.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _harden_deployed_environments(self) -> "Settings":
        """Refuse to boot a deployed environment on development defaults.

        `local` and `development` are left exactly as shipped so that a fresh
        clone still runs with zero configuration -- SQLite, in-memory graph,
        offline LLM and the seeded demo users. In `staging` and `production`
        the same defaults are deployment mistakes, so they are either forced to
        the safe value (`debug`, `seed_demo_users`) or rejected outright
        (`jwt_secret_key`, `neo4j_password`), which turns a silent security hole
        into a startup failure with a named remedy.

        Raises:
            ValueError: When a hardened environment is configured with a
                development secret that has no safe automatic replacement.
        """
        if self.environment not in HARDENED_ENVIRONMENTS:
            return self

        problems: list[str] = []

        if self.jwt_secret_key == DEV_JWT_SECRET:
            problems.append(
                "JWT_SECRET_KEY is still the shipped development value; tokens "
                "signed with it are forgeable by anyone who has read the source. "
                "Set JWT_SECRET_KEY to a random secret (e.g. `openssl rand -hex 32`)."
            )

        if self.graph_backend == "neo4j" and self.neo4j_password == DEV_NEO4J_PASSWORD:
            problems.append(
                "NEO4J_PASSWORD is still the shipped development value. "
                "Set NEO4J_PASSWORD to the deployed database's real password."
            )

        if self.graph_backend != "neo4j":
            problems.append(
                "GRAPH_BACKEND is 'memory', which keeps the lineage graph in one "
                "process. Schema edits made by one worker would be invisible to "
                "the others, so the graph would appear to update intermittently. "
                "Set GRAPH_BACKEND=neo4j for any multi-worker deployment."
            )

        if problems:
            raise ValueError(
                f"Refusing to start in environment '{self.environment}':\n  - "
                + "\n  - ".join(problems)
            )

        # Safe to correct automatically rather than fail: neither carries a
        # value the operator could have meant in a deployed environment.
        object.__setattr__(self, "debug", False)
        object.__setattr__(self, "seed_demo_users", False)
        return self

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
