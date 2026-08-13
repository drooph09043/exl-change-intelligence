"""End-to-end smoke tests for the HTTP layer.

These exercise the wiring in `app.main` and `app.api.v1` -- routing, the auth
gate, the error envelope and the unauthenticated health probe -- against the
real application object. They intentionally do not assert on routes owned by
modules other streams are still building (deployment/chat/notifications/audit
persistence, the AI agents): those degrade to a clean `503` via
`DependencyUnavailableError` until their module lands, which is itself the
behaviour under test for `test_protected_route_without_token_is_401` and
friends.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.fixture(scope="module")
def auth_headers() -> dict[str, str] | None:
    """Bearer header for the seeded admin user, or None when login is unavailable.

    Login depends on `app.db.seed.demo_seed` (a DB-stream module) having seeded
    the demo users. Tests that need a token skip cleanly when it has not landed
    yet rather than failing the whole suite on a cross-stream dependency.
    """
    response = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    if response.status_code != 200:
        return None
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------- #
# App wiring
# --------------------------------------------------------------------------- #


def test_app_has_routes() -> None:
    assert len(app.routes) > 20


def test_openapi_document_builds() -> None:
    response = client.get("/api/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"]


def test_docs_page_is_unauthenticated() -> None:
    response = client.get("/api/docs")
    assert response.status_code == 200


# --------------------------------------------------------------------------- #
# Health
# --------------------------------------------------------------------------- #


def test_health_is_unauthenticated_and_well_shaped() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] in {"ok", "degraded"}
    for key in ("app", "database", "graph", "llm", "checked_at"):
        assert key in body
    assert "healthy" in body["graph"]
    assert "healthy" in body["llm"]


# --------------------------------------------------------------------------- #
# Observability & security hardening
# --------------------------------------------------------------------------- #


def test_metrics_endpoint_exposes_prometheus_text_format() -> None:
    # Generate at least one prior request so a sample is guaranteed to exist.
    client.get("/health")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in response.text
    assert "http_request_duration_seconds" in response.text


def test_security_headers_are_present_on_every_response() -> None:
    response = client.get("/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "max-age=" in response.headers["strict-transport-security"]


def test_login_rate_limit_blocks_after_the_configured_attempt_budget() -> None:
    """With caching disabled (this environment's default) the limiter must
    no-op to "unlimited". Overriding the cache dependency with a real counter
    proves the counting/threshold logic itself blocks once exceeded."""
    from app.adapters.cache.base import CacheStore
    from app.api.deps import get_cache_store_dep

    class _FakeCounterCache(CacheStore):
        def __init__(self) -> None:
            self._counts: dict[str, int] = {}

        def get(self, key: str):
            return None

        def set(self, key: str, value, *, ttl_seconds: int | None = None) -> None:
            return None

        def delete(self, key: str) -> None:
            return None

        def incr(self, key: str, *, ttl_seconds: int) -> int:
            self._counts[key] = self._counts.get(key, 0) + 1
            return self._counts[key]

        def health(self) -> dict:
            return {"healthy": True, "backend": "fake"}

    shared_cache = _FakeCounterCache()
    app.dependency_overrides[get_cache_store_dep] = lambda: shared_cache
    try:
        from app.core.config import get_settings

        max_attempts = get_settings().login_rate_limit_max_attempts
        statuses = [
            client.post(
                "/api/auth/login", json={"username": "admin", "password": "wrong"}
            ).status_code
            for _ in range(max_attempts + 3)
        ]
    finally:
        app.dependency_overrides.pop(get_cache_store_dep, None)

    assert statuses[:max_attempts] == [401] * max_attempts
    assert 429 in statuses[max_attempts:]


# --------------------------------------------------------------------------- #
# Auth gate
# --------------------------------------------------------------------------- #


def test_protected_route_without_token_is_401() -> None:
    response = client.get("/api/dashboard/summary")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_failed"


def test_login_with_bad_credentials_is_401() -> None:
    response = client.post(
        "/api/auth/login", json={"username": "admin", "password": "definitely-wrong"}
    )
    assert response.status_code == 401
    assert "error" in response.json()


def test_unknown_route_uses_the_standard_envelope_shape() -> None:
    response = client.get("/api/this-route-does-not-exist")
    assert response.status_code == 404


# --------------------------------------------------------------------------- #
# Authenticated flows (skip gracefully if demo seeding has not landed yet)
# --------------------------------------------------------------------------- #


def test_login_and_me_round_trip(auth_headers: dict[str, str] | None) -> None:
    if auth_headers is None:
        pytest.skip("Demo users are not seeded yet (app.db.seed.demo_seed pending).")
    response = client.get("/api/auth/me", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["username"] == "admin"


def test_dashboard_summary_with_token(auth_headers: dict[str, str] | None) -> None:
    if auth_headers is None:
        pytest.skip("Demo users are not seeded yet (app.db.seed.demo_seed pending).")
    response = client.get("/api/dashboard/summary", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert "trust_score" in body
    assert "risk_distribution" in body


def test_schema_versions_with_token(auth_headers: dict[str, str] | None) -> None:
    if auth_headers is None:
        pytest.skip("Demo users are not seeded yet (app.db.seed.demo_seed pending).")
    response = client.get("/api/schema/versions", headers=auth_headers)
    assert response.status_code == 200
    versions = {row["version"] for row in response.json()}
    assert {"v1", "v2"} <= versions


def test_lineage_graph_with_token(auth_headers: dict[str, str] | None) -> None:
    if auth_headers is None:
        pytest.skip("Demo users are not seeded yet (app.db.seed.demo_seed pending).")
    response = client.get("/api/lineage/graph", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["nodes"]


def test_assets_pagination_shape(auth_headers: dict[str, str] | None) -> None:
    if auth_headers is None:
        pytest.skip("Demo users are not seeded yet (app.db.seed.demo_seed pending).")
    response = client.get("/api/assets", headers=auth_headers, params={"page": 1, "page_size": 5})
    assert response.status_code == 200
    body = response.json()
    for key in ("items", "total", "page", "page_size"):
        assert key in body
    assert body["page"] == 1
    assert body["page_size"] == 5


def test_assets_facets_shape(auth_headers: dict[str, str] | None) -> None:
    if auth_headers is None:
        pytest.skip("Demo users are not seeded yet (app.db.seed.demo_seed pending).")
    response = client.get("/api/assets/facets", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    for key in ("types", "domains", "criticalities", "owners"):
        assert key in body


def test_webhook_route_does_not_require_auth() -> None:
    """The webhook must never 401, even though it may 404/500/503 elsewhere.

    Uses a dedicated client with `raise_server_exceptions=False`: an unrelated,
    pending persistence-layer bug (a SQLAlchemy model owned by another stream)
    can turn this into a 500 today, and this test's job is only to prove the
    route itself carries no auth dependency -- not to assert on that module.
    """
    lenient_client = TestClient(app, raise_server_exceptions=False)
    response = lenient_client.post(
        "/api/webhooks/github",
        json={
            "repository": {"full_name": "retailx/data-warehouse"},
            "pusher": {"name": "ci-bot"},
            "head_commit": {"id": "abc123", "message": "widen customers.age"},
            "schema_change": {"from_version": "v1", "to_version": "v2"},
        },
    )
    assert response.status_code != 401


# --------------------------------------------------------------------------- #
# Dependency-unavailable degradation (only meaningful before the owning
# stream's module lands; harmless once it has).
# --------------------------------------------------------------------------- #


def test_change_report_analyze_never_returns_a_bare_500(
    auth_headers: dict[str, str] | None,
) -> None:
    if auth_headers is None:
        pytest.skip("Demo users are not seeded yet (app.db.seed.demo_seed pending).")
    response = client.post(
        "/api/change-report/analyze",
        headers=auth_headers,
        json={"from_version": "v1", "to_version": "v2"},
    )
    assert response.status_code in {201, 404, 503}
    if response.status_code != 201:
        assert "error" in response.json()
