"""Throttling on the expensive routes, and the config parsing beside it.

`analyze` runs the whole pipeline and, on the deep route, a bounded tool loop
against a hosted model. Unthrottled, one caller in a retry loop costs real
money. These tests pin that the ceiling exists, that it only applies where it
should, and that a throttled caller is told when to come back.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.rate_limit import DEFAULT_LIMITS, RateLimitMiddleware


@pytest.fixture
def app() -> Iterator[TestClient]:
    """A minimal app carrying the middleware, limited to 3/min on one route."""
    application = FastAPI()
    application.add_middleware(RateLimitMiddleware, limits={"/limited": 3})

    @application.get("/limited")
    def limited() -> dict[str, bool]:
        return {"ok": True}

    @application.get("/open")
    def open_route() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(application) as client:
        yield client


class TestTheCeiling:
    def test_a_burst_up_to_the_limit_is_allowed(self, app: TestClient) -> None:
        """A new client starts with a full bucket, so normal use never trips."""
        assert [app.get("/limited").status_code for _ in range(3)] == [200, 200, 200]

    def test_the_next_request_is_refused(self, app: TestClient) -> None:
        for _ in range(3):
            app.get("/limited")
        assert app.get("/limited").status_code == 429

    def test_a_refusal_says_when_to_retry(self, app: TestClient) -> None:
        for _ in range(3):
            app.get("/limited")
        response = app.get("/limited")

        assert response.headers.get("Retry-After")
        assert int(response.headers["Retry-After"]) >= 1
        body = response.json()
        assert body["error"]["code"] == "rate_limited"
        assert body["error"]["detail"]["retry_after_seconds"] >= 1

    def test_unlisted_routes_are_untouched(self, app: TestClient) -> None:
        """Reads are cheap and frequent; throttling them would break the UI."""
        assert all(app.get("/open").status_code == 200 for _ in range(30))

    def test_clients_are_limited_independently(self, app: TestClient) -> None:
        """One noisy caller must not lock everyone else out."""
        for _ in range(4):
            app.get("/limited", headers={"X-Forwarded-For": "10.0.0.1"})
        assert app.get("/limited", headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 429
        assert app.get("/limited", headers={"X-Forwarded-For": "10.0.0.2"}).status_code == 200

    def test_preflight_is_never_throttled(self, app: TestClient) -> None:
        """A throttled OPTIONS would surface in the browser as a CORS error."""
        assert all(app.options("/limited").status_code != 429 for _ in range(10))


class TestTheProtectedRoutes:
    def test_the_expensive_endpoints_are_covered(self) -> None:
        assert "/api/change-report/analyze" in DEFAULT_LIMITS
        assert "/api/chat" in DEFAULT_LIMITS

    def test_every_limit_is_positive(self) -> None:
        assert all(limit > 0 for limit in DEFAULT_LIMITS.values())


class TestListSettingsParseBothFormats:
    """Regression guard: the documented format used to crash startup.

    pydantic-settings JSON-decodes complex types straight from the
    environment, before any validator runs, so the comma-separated form in
    `.env.example` raised a SettingsError. Following the project's own setup
    instructions stopped the app from booting.
    """

    @pytest.mark.parametrize("field", ["cors_origins", "allowed_hosts"])
    def test_comma_separated(self, field: str) -> None:
        settings = Settings(_env_file=None, **{field: "http://a.com, http://b.com"})  # type: ignore[arg-type]
        assert getattr(settings, field) == ["http://a.com", "http://b.com"]

    @pytest.mark.parametrize("field", ["cors_origins", "allowed_hosts"])
    def test_json_array(self, field: str) -> None:
        settings = Settings(_env_file=None, **{field: '["http://a.com","http://b.com"]'})  # type: ignore[arg-type]
        assert getattr(settings, field) == ["http://a.com", "http://b.com"]

    def test_a_real_list_still_works(self) -> None:
        settings = Settings(_env_file=None, cors_origins=["http://a.com"])  # type: ignore[arg-type]
        assert settings.cors_origins == ["http://a.com"]

    def test_blank_entries_are_dropped(self) -> None:
        settings = Settings(_env_file=None, cors_origins="http://a.com,, ,http://b.com")  # type: ignore[arg-type]
        assert settings.cors_origins == ["http://a.com", "http://b.com"]
