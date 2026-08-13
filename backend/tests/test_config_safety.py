"""Unit tests for `Settings.check_production_safety` -- the one startup check
in the platform designed to crash the process rather than degrade.
"""

from __future__ import annotations

import pytest

from app.core.config import DEFAULT_JWT_SECRET_KEY, Settings


def test_refuses_to_boot_in_production_with_the_default_secret() -> None:
    settings = Settings(environment="production", jwt_secret_key=DEFAULT_JWT_SECRET_KEY)

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        settings.check_production_safety()


def test_boots_in_production_with_a_real_secret() -> None:
    settings = Settings(environment="production", jwt_secret_key="a-real-unique-secret")

    settings.check_production_safety()  # must not raise


def test_boots_locally_even_with_the_default_secret() -> None:
    settings = Settings(environment="local", jwt_secret_key=DEFAULT_JWT_SECRET_KEY)

    settings.check_production_safety()  # must not raise -- local/dev is exempt
