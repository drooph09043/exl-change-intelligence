"""End-to-end HTTP tests for the schema write path.

These exercise the property the whole iteration exists to deliver: a column
edited through the API changes the lineage graph and the computed impact, in
the same process, without a restart.

The catalog is a process-wide singleton backed by real files, so each test
restores `metadata/schemas/` afterwards and resets the caches. Any test that
leaked state here would corrupt the shipped demo, so the fixture is
deliberately aggressive about cleanup.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app

DRAFT = "apitest-draft"


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A client whose catalog mutations are rolled back afterwards."""
    schema_dir = get_settings().metadata_dir / "schemas"
    backup = {path: path.read_bytes() for path in schema_dir.glob("*.json")}

    with TestClient(app) as test_client:
        yield test_client

    for path in schema_dir.glob("*.json"):
        if path not in backup:
            path.unlink(missing_ok=True)
    for path, payload in backup.items():
        path.write_bytes(payload)

    from app.adapters.graph.factory import get_graph_store
    from app.services.catalog import get_catalog
    from app.services.graph_builder import populate_graph_store

    populate_graph_store(get_graph_store(), get_catalog(refresh=True))


def _auth(client: TestClient, username: str = "admin", password: str = "admin123") -> dict[str, str]:
    """Log in and return an Authorization header."""
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _create_draft(client: TestClient, headers: dict[str, str]) -> str:
    """Branch a draft from v2 and return its name."""
    response = client.post(
        "/api/schema/versions",
        headers=headers,
        json={"from_version": "v2", "version": DRAFT},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["version"])


class TestWritePathHappyCase:
    def test_draft_appears_in_the_version_list(self, client: TestClient) -> None:
        headers = _auth(client)
        version = _create_draft(client, headers)

        listed = client.get("/api/schema/versions", headers=headers).json()
        assert version in {row["version"] for row in listed}

    def test_add_column_is_visible_immediately(self, client: TestClient) -> None:
        headers = _auth(client)
        version = _create_draft(client, headers)

        response = client.post(
            f"/api/schema/versions/{version}/tables/customers/columns",
            headers=headers,
            json={"column": {"name": "zz_api_col", "data_type": "TEXT"}},
        )
        assert response.status_code == 201, response.text

        fetched = client.get(f"/api/schema/versions/{version}", headers=headers).json()
        customers = next(t for t in fetched["tables"] if t["name"] == "customers")
        assert "zz_api_col" in [c["name"] for c in customers["columns"]]

    def test_rename_returns_a_diff_against_the_baseline(self, client: TestClient) -> None:
        """The response carries the blast radius without a second round trip."""
        headers = _auth(client)
        version = _create_draft(client, headers)

        response = client.patch(
            f"/api/schema/versions/{version}/tables/customers/columns/birth_date",
            headers=headers,
            params={"baseline": "v1"},
            json={"name": "date_of_birth"},
        )
        assert response.status_code == 200, response.text
        body = response.json()

        assert body["kind"] == "update_column"
        assert body["before"]["name"] == "birth_date"
        assert body["after"]["name"] == "date_of_birth"
        assert body["diff"] is not None
        assert body["diff"]["changes"]

    def test_publish_then_discard_round_trip(self, client: TestClient) -> None:
        headers = _auth(client)
        version = _create_draft(client, headers)

        published = client.post(
            f"/api/schema/versions/{version}/publish",
            headers=headers,
            json={"as_version": "apitest"},
        )
        assert published.status_code == 200, published.text
        assert published.json()["version"] == "apitest"

        # The draft is gone; the published version is not deletable.
        assert client.delete(f"/api/schema/versions/{version}", headers=headers).status_code == 404
        assert client.delete("/api/schema/versions/apitest", headers=headers).status_code == 422


class TestGraphReactsToTheEdit:
    """The point of the whole workstream."""

    def test_dropping_a_column_changes_the_computed_impact(
        self, client: TestClient
    ) -> None:
        headers = _auth(client)
        version = _create_draft(client, headers)

        before = client.post(
            "/api/change-report/analyze",
            headers=headers,
            json={"from_version": "v1", "to_version": version},
        )
        assert before.status_code == 201, before.text
        before_assets = len(before.json()["impacted_assets"])

        dropped = client.delete(
            f"/api/schema/versions/{version}/tables/customers/columns/email",
            headers=headers,
        )
        assert dropped.status_code == 200, dropped.text

        after = client.post(
            "/api/change-report/analyze",
            headers=headers,
            json={"from_version": "v1", "to_version": version},
        )
        assert after.status_code == 201, after.text

        # A dropped column is a new breaking change, so the analysis must move.
        assert after.json()["risk"]["score"] != before.json()["risk"]["score"] or (
            len(after.json()["impacted_assets"]) != before_assets
        )

    def test_added_draft_column_stays_out_of_the_baseline_graph(
        self, client: TestClient
    ) -> None:
        headers = _auth(client)
        version = _create_draft(client, headers)

        client.post(
            f"/api/schema/versions/{version}/tables/customers/columns",
            headers=headers,
            json={"column": {"name": "zz_graph_col", "data_type": "TEXT"}},
        )

        from app.adapters.graph.factory import get_graph_store

        node_names = {
            str(getattr(node, "name", "")).lower()
            for node in get_graph_store().list_nodes()
        }
        # The graph materialises the *baseline* (live) version, never a draft,
        # so a column added to a draft must NOT appear as a node. This asserts
        # that boundary rather than the intuitive-but-wrong opposite.
        assert "zz_graph_col" not in node_names


class TestWriteGuards:
    def test_published_versions_are_rejected(self, client: TestClient) -> None:
        headers = _auth(client)
        response = client.patch(
            "/api/schema/versions/v1/tables/customers/columns/birth_date",
            headers=headers,
            json={"name": "hacked"},
        )
        assert response.status_code == 422
        assert "immutable" in response.text.lower()

    def test_dry_run_does_not_write(self, client: TestClient) -> None:
        headers = _auth(client)
        version = _create_draft(client, headers)

        response = client.delete(
            f"/api/schema/versions/{version}/tables/customers/columns/birth_date",
            headers=headers,
            params={"dry_run": True},
        )
        assert response.status_code == 200, response.text
        assert response.json()["dry_run"] is True

        fetched = client.get(f"/api/schema/versions/{version}", headers=headers).json()
        customers = next(t for t in fetched["tables"] if t["name"] == "customers")
        assert "birth_date" in [c["name"] for c in customers["columns"]]

    def test_unauthenticated_writes_are_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/schema/versions", json={"from_version": "v2", "version": "nope-draft"}
        )
        assert response.status_code == 401

    def test_analyst_cannot_edit(self, client: TestClient) -> None:
        """Read access must not imply write access."""
        headers = _auth(client, username="analyst", password="analyst123")
        response = client.post(
            "/api/schema/versions",
            headers=headers,
            json={"from_version": "v2", "version": "analyst-draft"},
        )
        assert response.status_code == 403, response.text
