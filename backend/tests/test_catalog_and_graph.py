"""Tests for catalog loading and lineage graph construction.

These run against the real `metadata/` tree rather than fixtures: the catalog is
a shipped artefact of the product, and a typo in it silently under-reports
impact, which is precisely the failure this platform exists to prevent.
"""

from __future__ import annotations

import json

import pytest

from app.domain.enums import AssetType
from app.services.catalog import CatalogLoader, get_catalog
from app.services.graph_builder import (
    GraphBuilder,
    column_node_id,
    node_id_for_target,
    populate_graph_store,
    table_node_id,
)


@pytest.fixture(scope="module")
def catalog():
    """The real, on-disk metadata catalog."""
    return get_catalog()


@pytest.fixture(scope="module")
def graph(catalog):
    """The lineage graph built from the real catalog."""
    return GraphBuilder(catalog).build()


# --------------------------------------------------------------------------- #
# Catalog loading
# --------------------------------------------------------------------------- #


def test_catalog_loads_every_declared_asset_type(catalog):
    counts = catalog.asset_counts()
    assert counts["schema_versions"] >= 2
    assert counts["dashboards"] == 5
    assert counts["ml_models"] == 3
    assert counts["apis"] == 4
    assert counts["pipelines"] >= 6
    assert counts["contracts"] >= 4
    assert counts["kpis"] > 0


def test_baseline_and_latest_versions_differ(catalog):
    # Published versions only: editing the app writes drafts into the same
    # directory, and having used the app must not fail the test suite.
    assert catalog.baseline_version().version == "v1"
    assert catalog.latest_version().version == "v2"
    assert catalog.published_version_names() == ["v1", "v2"]


def test_version_lookup_rejects_unknown_name(catalog):
    from app.core.exceptions import NotFoundError

    with pytest.raises(NotFoundError):
        catalog.version("v99")


def test_missing_optional_file_does_not_raise(tmp_path):
    """A catalog with only schemas must still load."""
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "v1.json").write_text(
        json.dumps(
            {
                "version": "v1",
                "tables": [
                    {
                        "name": "customers",
                        "columns": [{"name": "customer_id", "data_type": "INTEGER"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    catalog = CatalogLoader(metadata_dir=tmp_path).load()

    assert catalog.dashboards == []
    assert catalog.apis == []
    assert catalog.version("v1").table("customers") is not None


def test_missing_metadata_directory_raises(tmp_path):
    from app.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        CatalogLoader(metadata_dir=tmp_path / "nope").load()


def test_every_declared_dependency_resolves_to_a_real_column(catalog):
    """The whole product rests on these strings being correct."""
    baseline = catalog.baseline_version()
    valid = {t.name.lower() for t in baseline.tables}
    valid |= {
        f"{t.name.lower()}.{c.name.lower()}"
        for t in baseline.tables
        for c in t.columns
    }

    unresolved: list[str] = []
    for dashboard in catalog.dashboards:
        for dep in dashboard.depends_on:
            if dep.lower() not in valid:
                unresolved.append(f"{dashboard.id} -> {dep}")
        for kpi in dashboard.kpis:
            for dep in kpi.depends_on:
                if dep.lower() not in valid:
                    unresolved.append(f"{kpi.id} -> {dep}")
    for model in catalog.ml_models:
        for dep in [*model.depends_on, *(f.source for f in model.features)]:
            if dep.lower() not in valid:
                unresolved.append(f"{model.id} -> {dep}")
    for api in catalog.apis:
        for dep in api.all_dependencies:
            if dep.lower() not in valid:
                unresolved.append(f"{api.id} -> {dep}")
    for pipeline in catalog.pipelines:
        for dep in pipeline.depends_on:
            if dep.lower() not in valid:
                unresolved.append(f"{pipeline.id} -> {dep}")
    for contract in catalog.contracts:
        for dep in contract.depends_on:
            if dep.lower() not in valid:
                unresolved.append(f"{contract.id} -> {dep}")

    assert not unresolved, f"Unresolved metadata dependencies: {unresolved}"


def test_every_source_table_feeds_at_least_one_pipeline(catalog):
    covered = {
        dep.split(".")[0].lower()
        for pipeline in catalog.pipelines
        for dep in pipeline.depends_on
    }
    tables = {t.name.lower() for t in catalog.baseline_version().tables}
    assert not tables - covered, f"Tables with no pipeline: {sorted(tables - covered)}"


# --------------------------------------------------------------------------- #
# Node id convention
# --------------------------------------------------------------------------- #


def test_node_id_helpers_follow_the_documented_convention():
    assert table_node_id("Customers") == "table:customers"
    assert column_node_id("Customers", "Age") == "column:customers.age"
    assert node_id_for_target("customers") == "table:customers"
    assert node_id_for_target("customers.age") == "column:customers.age"


# --------------------------------------------------------------------------- #
# Graph construction
# --------------------------------------------------------------------------- #


def test_graph_has_no_unresolved_references_or_orphans(catalog):
    builder = GraphBuilder(catalog)
    builder.build()
    assert builder.unresolved_references == []
    assert builder.orphan_nodes == []


def test_graph_contains_a_node_per_table_and_column(catalog, graph):
    baseline = catalog.baseline_version()
    ids = {n.id for n in graph.nodes}
    for table in baseline.tables:
        assert table_node_id(table.name) in ids
        for column in table.columns:
            assert column_node_id(table.name, column.name) in ids


def test_graph_covers_every_asset_type(graph):
    present = {n.asset_type for n in graph.nodes}
    for expected in (
        AssetType.TABLE,
        AssetType.COLUMN,
        AssetType.DASHBOARD,
        AssetType.KPI,
        AssetType.ML_MODEL,
        AssetType.API,
        AssetType.PIPELINE,
        AssetType.DATA_CONTRACT,
    ):
        assert expected in present, f"No {expected.value} nodes in the graph"


def test_edges_only_reference_existing_nodes(graph):
    ids = {n.id for n in graph.nodes}
    for edge in graph.edges:
        assert edge.source in ids
        assert edge.target in ids


def test_roots_are_exactly_the_tables(graph):
    table_ids = {n.id for n in graph.nodes if n.asset_type is AssetType.TABLE}
    assert set(graph.root_ids) == table_ids


# --------------------------------------------------------------------------- #
# Traversal
# --------------------------------------------------------------------------- #


def test_customers_age_reaches_the_headline_demo_assets(catalog):
    """The v1 -> v2 story depends on these specific assets being reachable."""
    from app.adapters.graph.factory import create_graph_store

    store = create_graph_store("memory")
    populate_graph_store(store, catalog)

    reachable = {n.id for n in store.downstream("column:customers.age", max_depth=10).nodes}

    for expected in (
        "model_customer_churn",
        "api_customer",
        "dash_customer_analytics",
        "dash_executive",
        "contract_customer_v1",
        "contract_customer_demographics_v1",
        "pipe_customer_360",
    ):
        assert expected in reachable, f"{expected} is not downstream of customers.age"


def test_populate_graph_store_is_idempotent(catalog):
    from app.adapters.graph.factory import create_graph_store

    store = create_graph_store("memory")
    first = populate_graph_store(store, catalog)
    second = populate_graph_store(store, catalog)
    assert first == second
