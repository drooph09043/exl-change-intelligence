"""Deployment-hardening rules on `Settings`.

The platform's quickstart promise is that a fresh clone runs with zero
configuration, so `local` must keep every development default. The same
defaults in a deployed environment are security holes, so `staging` and
`production` either correct them or refuse to boot. These tests pin both
halves of that contract -- the second half is the one that silently regresses.
"""

from __future__ import annotations

import pytest

from app.core.config import DEV_JWT_SECRET, DEV_NEO4J_PASSWORD, Settings

#: A stand-in for a real operator-supplied secret.
REAL_SECRET = "0f4c1b9a7e2d5c8f3a6b0d9e2c5f8a1b4d7e0c3f6a9b2d5e8c1f4a7b0d3e6c9f"


def _settings(**overrides: object) -> Settings:
    """Build settings from explicit values, ignoring any ambient .env file."""
    base: dict[str, object] = {
        "_env_file": None,
        # A hardened environment requires the shared graph backend and a real
        # database password; supply both so each test isolates the one rule it
        # is actually asserting.
        "graph_backend": "neo4j",
        "neo4j_password": "a-real-database-password",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


class TestLocalKeepsZeroConfig:
    """`local` must not be hardened -- the quickstart depends on it."""

    def test_local_keeps_debug_and_demo_users(self) -> None:
        settings = _settings(environment="local")
        assert settings.debug is True
        assert settings.seed_demo_users is True

    def test_local_tolerates_the_dev_secret(self) -> None:
        settings = _settings(environment="local", jwt_secret_key=DEV_JWT_SECRET)
        assert settings.jwt_secret_key == DEV_JWT_SECRET

    def test_development_is_also_left_alone(self) -> None:
        settings = _settings(environment="development")
        assert settings.debug is True
        assert settings.seed_demo_users is True


class TestHardenedEnvironmentsRejectDevSecrets:
    """Values with no safe automatic replacement must fail startup."""

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_dev_jwt_secret_is_rejected(self, environment: str) -> None:
        with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
            _settings(environment=environment, jwt_secret_key=DEV_JWT_SECRET)

    def test_dev_neo4j_password_is_rejected_when_neo4j_is_used(self) -> None:
        with pytest.raises(ValueError, match="NEO4J_PASSWORD"):
            _settings(
                environment="production",
                jwt_secret_key=REAL_SECRET,
                graph_backend="neo4j",
                neo4j_password=DEV_NEO4J_PASSWORD,
            )

    def test_memory_backend_is_rejected_outright(self) -> None:
        """The in-memory graph lives in one process.

        With more than one worker, a schema edit applied by worker A would be
        invisible to worker B, so the lineage graph would appear to update
        intermittently. A deployed environment must use the shared backend.
        """
        with pytest.raises(ValueError, match="GRAPH_BACKEND"):
            _settings(
                environment="production",
                jwt_secret_key=REAL_SECRET,
                graph_backend="memory",
            )

    def test_the_error_names_every_problem_at_once(self) -> None:
        """One boot attempt should surface both faults, not just the first."""
        with pytest.raises(ValueError) as exc_info:
            _settings(
                environment="production",
                jwt_secret_key=DEV_JWT_SECRET,
                graph_backend="neo4j",
                neo4j_password=DEV_NEO4J_PASSWORD,
            )
        message = str(exc_info.value)
        assert "JWT_SECRET_KEY" in message
        assert "NEO4J_PASSWORD" in message


class TestHardenedEnvironmentsForceSafeValues:
    """Values that can be corrected automatically are, without failing boot."""

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_debug_and_demo_users_are_forced_off(self, environment: str) -> None:
        settings = _settings(
            environment=environment,
            jwt_secret_key=REAL_SECRET,
            debug=True,
            seed_demo_users=True,
        )
        assert settings.debug is False
        assert settings.seed_demo_users is False

    def test_a_real_secret_boots_cleanly(self) -> None:
        settings = _settings(environment="production", jwt_secret_key=REAL_SECRET)
        assert settings.jwt_secret_key == REAL_SECRET
        assert settings.is_production is True
