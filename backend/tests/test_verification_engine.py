"""Tests for the Verified Impact Engine (`app.engines.verification_engine`).

Two independent, deterministic layers are exercised here:

1. `ShadowLineageDetector` (static) -- parses real pipeline SQL / KPI formulas
   and diffs the columns actually touched against declared `depends_on`
   metadata.
2. `ExecutableProofEngine` (dynamic) -- runs real, transpiled pipeline SQL
   against an ephemeral SQLite sandbox seeded from `seed/data/*.csv`, before
   and after a proposed schema change.

The flagship `customers.age -> customers.birth_date` rename (the RetailX
v1 -> v2 demo fixture pinned in `tests/test_analysis_engines.py`) is used
here too: it must reproduce a literal sandbox failure, not just a predicted
one.
"""

from __future__ import annotations

import sqlite3

import pytest

from app.adapters.graph.factory import create_graph_store
from app.core.config import get_settings
from app.domain.catalog import Pipeline
from app.domain.enums import BreakingSeverity, ChangeType, Criticality
from app.domain.models import ColumnDefinition, SchemaChange, SchemaDiff, TableSchema
from app.engines.diff_engine import SchemaDiffEngine
from app.engines.impact_engine import ImpactEngine
from app.engines.verification_engine import (
    ExecutableProofEngine,
    ShadowLineageDetector,
    VerificationEngine,
    extract_column_references,
)
from app.services import sandbox_db
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


@pytest.fixture(scope="module")
def store(catalog):
    graph_store = create_graph_store("memory")
    populate_graph_store(graph_store, catalog)
    return graph_store


@pytest.fixture(scope="module")
def demo_diff(catalog):
    return SchemaDiffEngine().diff(catalog.version("v1"), catalog.version("v2"))


@pytest.fixture(scope="module")
def demo_impact(store, catalog, demo_diff):
    return ImpactEngine(store, catalog).analyse(demo_diff)


# --------------------------------------------------------------------------- #
# Static layer: column-reference extraction
# --------------------------------------------------------------------------- #


def test_extract_column_references_resolves_aliases_against_real_pipeline_sql(catalog):
    """`pipe_customer_360` joins three aliased tables; every column it reads
    must resolve to its real table, not the alias."""
    pipeline = next(p for p in catalog.pipelines if p.id == "pipe_customer_360")

    refs = extract_column_references(pipeline.sql)

    assert "customers.age" in refs
    assert "customers.customer_id" in refs
    assert "orders.customer_id" in refs
    assert "payments.customer_id" in refs
    assert not any(ref.startswith("c.") or ref.startswith("o.") for ref in refs)


def test_extract_column_references_resolves_the_single_unqualified_table():
    """A single-table query with no alias still resolves bare column names."""
    refs = extract_column_references("SELECT age, first_name FROM customers")

    assert refs == {"customers.age", "customers.first_name"}


def test_shadow_lineage_detector_reports_full_trust_for_every_shipped_pipeline(catalog):
    """Every shipped pipeline's declared `depends_on` is fully backed by its
    real SQL, with zero shadow or stale findings -- confirmed by running this
    exact extraction against all 9 pipelines in the catalog."""
    verifications = ShadowLineageDetector().verify_pipelines(catalog.pipelines)

    assert len(verifications) == len(catalog.pipelines)
    for verification in verifications:
        assert verification.parsed is True
        assert verification.trust_score == 100.0, (
            f"{verification.asset_id} has unexpected drift: "
            f"{[sd.detail for sd in verification.shadow_dependencies]}"
        )
        assert verification.shadow_dependencies == []


def test_shadow_lineage_detector_flags_an_undeclared_dependency():
    """Synthetic fixture: a pipeline whose real SQL reads a column that is
    NOT in its declared `depends_on` must surface as an undeclared ('shadow')
    dependency, and drag the trust score below 100."""
    pipeline = Pipeline(
        id="pipe_synthetic",
        name="Synthetic Pipeline",
        criticality=Criticality.TIER_2,
        sql="SELECT c.customer_id, c.email FROM customers c",
        depends_on=["customers.customer_id"],
    )

    [verification] = ShadowLineageDetector().verify_pipelines([pipeline])

    assert verification.parsed is True
    assert verification.trust_score < 100.0
    shadow_refs = {sd.reference: sd.kind for sd in verification.shadow_dependencies}
    assert shadow_refs.get("customers.email") == "undeclared"


def test_shadow_lineage_detector_flags_a_stale_declaration():
    """Synthetic fixture: a declared dependency the real SQL no longer
    touches must surface as 'stale', not silently disappear."""
    pipeline = Pipeline(
        id="pipe_synthetic_stale",
        name="Synthetic Stale Pipeline",
        criticality=Criticality.TIER_2,
        sql="SELECT c.customer_id FROM customers c",
        depends_on=["customers.customer_id", "customers.age"],
    )

    [verification] = ShadowLineageDetector().verify_pipelines([pipeline])

    assert verification.trust_score < 100.0
    shadow_refs = {sd.reference: sd.kind for sd in verification.shadow_dependencies}
    assert shadow_refs.get("customers.age") == "stale"


def test_shadow_lineage_detector_verifies_kpi_formulas_against_depends_on(catalog):
    """KPI formulas are bare expressions (no `FROM`), wrapped before parsing;
    every shipped KPI's fully-qualified formula columns must already be
    covered by its `depends_on` list."""
    dashboard = next(d for d in catalog.dashboards if d.kpis)
    kpi = dashboard.kpis[0]

    verifications = ShadowLineageDetector().verify_kpis([dashboard])

    matching = next(v for v in verifications if v.asset_id == kpi.id)
    assert matching.parsed is True


def test_shadow_lineage_detector_marks_assets_with_no_sql_as_unparsed():
    """An asset with no SQL/formula on file cannot be independently verified;
    it must be reported honestly (parsed=False, full trust) rather than
    faking a score."""
    pipeline = Pipeline(
        id="pipe_no_sql",
        name="No SQL Pipeline",
        criticality=Criticality.TIER_2,
        sql=None,
        depends_on=["customers.age"],
    )

    [verification] = ShadowLineageDetector().verify_pipelines([pipeline])

    assert verification.parsed is False
    assert verification.trust_score == 100.0
    assert verification.note


# --------------------------------------------------------------------------- #
# Sandbox database
# --------------------------------------------------------------------------- #


def test_build_sandbox_creates_tables_and_loads_seed_rows(catalog):
    settings = get_settings()
    baseline = catalog.baseline_version()

    conn = sandbox_db.build_sandbox(baseline, settings.seed_data_dir)
    try:
        rows = conn.execute("SELECT customer_id, age FROM customers LIMIT 5").fetchall()
        assert rows, "the customers table must be seeded from customers.csv"
    finally:
        conn.close()


def test_build_sandbox_leaves_a_table_empty_when_no_csv_exists():
    """A table with no matching CSV (e.g. one introduced by a proposed
    version) must still be created, just empty -- never an error."""
    from app.domain.models import SchemaVersion

    version = SchemaVersion(
        version="synthetic",
        tables=[
            TableSchema(
                name="brand_new_table",
                columns=[ColumnDefinition(name="id", data_type="INTEGER", primary_key=True)],
            )
        ],
    )

    conn = sandbox_db.build_sandbox(version, get_settings().seed_data_dir)
    try:
        rows = conn.execute("SELECT * FROM brand_new_table").fetchall()
        assert rows == []
    finally:
        conn.close()


def test_apply_schema_change_drops_a_column_in_place(catalog):
    settings = get_settings()
    conn = sandbox_db.build_sandbox(catalog.baseline_version(), settings.seed_data_dir)
    try:
        diff = SchemaDiff(
            from_version="v1",
            to_version="synthetic",
            changes=[
                SchemaChange(
                    change_type=ChangeType.COLUMN_REMOVED,
                    severity=BreakingSeverity.BREAKING,
                    table="customers",
                    column="age",
                    detail="drop age",
                )
            ],
        )
        applied = sandbox_db.apply_schema_change(conn, diff)
        assert applied

        with pytest.raises(sqlite3.Error):
            conn.execute("SELECT age FROM customers")
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Executable proof: the flagship customers.age -> customers.birth_date break
# --------------------------------------------------------------------------- #


def test_executable_proof_engine_reproduces_the_customers_age_breakage(
    catalog, demo_diff, demo_impact
):
    """The headline demo change renames `customers.age`. Any impacted
    pipeline that reads `age` directly must fail for real in the sandbox
    after the change, with a literal database error -- not a prediction."""
    settings = get_settings()
    proofs = ExecutableProofEngine(catalog, settings.seed_data_dir).prove(demo_diff, demo_impact)

    assert proofs, "at least one impacted pipeline must have SQL to prove against"

    customer_360_proof = next(p for p in proofs if p.pipeline_id == "pipe_customer_360")
    assert customer_360_proof.baseline_status == "success"
    assert customer_360_proof.post_change_status == "error"
    assert customer_360_proof.breaks is True
    assert "age" in (customer_360_proof.post_change_error or "").lower()


def test_executable_proof_engine_reports_no_break_for_an_unaffected_pipeline(
    catalog, demo_diff, demo_impact
):
    """`pipe_product_performance` never reads `customers.age` or
    `orders.total_amount` -- the two columns the v1 -> v2 diff renames -- so
    it must run cleanly in both the baseline and post-change sandbox."""
    settings = get_settings()
    proofs = ExecutableProofEngine(catalog, settings.seed_data_dir).prove(demo_diff, demo_impact)

    product_performance_proof = next(
        p for p in proofs if p.pipeline_id == "pipe_product_performance"
    )
    assert product_performance_proof.breaks is False
    assert product_performance_proof.post_change_status == "success"


def test_executable_proof_engine_returns_nothing_when_no_pipeline_is_impacted(catalog):
    """No impacted pipelines -> no sandbox is even built, and the result is an
    empty list, not an error."""
    settings = get_settings()
    empty_diff = SchemaDiff(from_version="v1", to_version="v1", changes=[])

    proofs = ExecutableProofEngine(catalog, settings.seed_data_dir).prove(empty_diff, [])

    assert proofs == []


# --------------------------------------------------------------------------- #
# Composition: VerificationEngine.verify
# --------------------------------------------------------------------------- #


def test_verification_engine_composes_both_layers_into_one_report(
    catalog, demo_diff, demo_impact
):
    """The composed report covers both layers: it verifies every pipeline and
    KPI in the whole catalog (static), independent of which change is being
    analysed, plus proves every pipeline the change actually impacts
    (dynamic). The shipped KPI `kpi_gross_revenue` genuinely declares a stale
    dependency on `orders.order_date` that its formula never reads -- real
    drift the static layer is designed to catch, not a synthetic fixture."""
    settings = get_settings()
    report = VerificationEngine(catalog, settings.seed_data_dir).verify(demo_diff, demo_impact)

    assert report.lineage_verifications
    assert report.execution_proofs
    assert report.shadow_dependency_count == 0
    assert report.stale_dependency_count >= 1
    assert report.overall_trust_score < 100.0
    assert report.confirmed_breakages >= 1

    stale_kpi = next(
        lv for lv in report.lineage_verifications if lv.asset_id == "kpi_gross_revenue"
    )
    assert any(sd.kind == "stale" for sd in stale_kpi.shadow_dependencies)

    breaking_proof = next(p for p in report.execution_proofs if p.breaks)
    assert "age" in breaking_proof.proof_summary.lower() or (
        "total_amount" in breaking_proof.proof_summary.lower()
    )
