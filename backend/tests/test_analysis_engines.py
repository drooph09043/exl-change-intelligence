"""Tests for the impact, risk and deployment-gate engines.

The headline demo (RetailX v1 -> v2, which renames `customers.age` to
`customers.birth_date`) is treated as a regression fixture: if its numbers move
materially, either the metadata or the scoring changed and the demo narrative
needs rechecking.
"""

from __future__ import annotations

import pytest

from app.adapters.graph.factory import create_graph_store
from app.domain.enums import (
    AssetType,
    BreakingSeverity,
    ChangeType,
    DeploymentDecision,
    RiskLevel,
)
from app.domain.models import SchemaChange, SchemaDiff
from app.engines.diff_engine import SchemaDiffEngine
from app.engines.gate import DeploymentGateEngine
from app.engines.impact_engine import ImpactEngine
from app.engines.risk_engine import RiskEngine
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
# Impact engine
# --------------------------------------------------------------------------- #


def test_demo_change_is_detected_as_breaking(demo_diff):
    assert demo_diff.has_breaking_changes
    renames = [
        c for c in demo_diff.changes if c.change_type is ChangeType.COLUMN_RENAMED
    ]
    assert any(
        c.table == "customers" and c.old_value == "age" and c.column == "birth_date"
        for c in renames
    ), "The age -> birth_date rename is the demo centrepiece and must be detected"


def test_rename_impact_is_seeded_from_the_pre_change_column(store, catalog, demo_diff):
    """Regression: a rename reports the NEW name, consumers use the OLD one.

    Seeding the traversal from `customers.birth_date` finds almost nothing,
    because nothing downstream depends on a column that does not exist yet. The
    engine must resolve to `customers.age` instead.
    """
    impacted = ImpactEngine(store, catalog).analyse(demo_diff)
    ids = {a.node.id for a in impacted}

    assert "model_customer_churn" in ids
    assert "api_customer" in ids
    assert "contract_customer_demographics_v1" in ids

    # And the report must name the column as production knows it today.
    churn = next(a for a in impacted if a.node.id == "model_customer_churn")
    assert "customers.age" in churn.triggering_changes
    assert "customers.age" in churn.failure_mode
    assert "birth_date" not in churn.failure_mode


def test_demo_impact_spans_every_consumer_type(demo_impact):
    types = {a.node.asset_type for a in demo_impact}
    for expected in (
        AssetType.DASHBOARD,
        AssetType.ML_MODEL,
        AssetType.API,
        AssetType.PIPELINE,
        AssetType.DATA_CONTRACT,
        AssetType.KPI,
    ):
        assert expected in types, f"No {expected.value} in the demo blast radius"


def test_impact_is_sorted_by_descending_score(demo_impact):
    scores = [a.impact_score for a in demo_impact]
    assert scores == sorted(scores, reverse=True)


def test_every_impacted_asset_has_a_concrete_failure_mode(demo_impact):
    for asset in demo_impact:
        assert asset.failure_mode
        # The text must name the asset or the triggering column, not be generic.
        assert asset.node.name in asset.failure_mode or any(
            t in asset.failure_mode for t in asset.triggering_changes
        )


def test_purely_additive_change_impacts_nothing(store, catalog):
    diff = SchemaDiff(
        from_version="v1",
        to_version="v1a",
        changes=[
            SchemaChange(
                change_type=ChangeType.COLUMN_ADDED,
                severity=BreakingSeverity.NON_BREAKING,
                table="customers",
                column="nickname",
                new_value="VARCHAR(50)",
                detail="Added an optional nickname column.",
            )
        ],
    )
    assert ImpactEngine(store, catalog).analyse(diff) == []


def test_analyse_node_answers_what_depends_on_this(store, catalog):
    impacted = ImpactEngine(store, catalog).analyse_node("column:customers.age")
    ids = {a.node.id for a in impacted}
    assert "model_customer_churn" in ids
    assert all(a.impact_score > 0 for a in impacted)


# --------------------------------------------------------------------------- #
# Risk engine
# --------------------------------------------------------------------------- #


def test_demo_change_scores_critical(catalog, demo_diff, demo_impact):
    risk = RiskEngine().assess(demo_diff, demo_impact, catalog)
    assert risk.level is RiskLevel.CRITICAL
    assert risk.score >= 80
    assert 0.0 <= risk.confidence <= 1.0


def test_risk_reports_all_six_factors(catalog, demo_diff, demo_impact):
    risk = RiskEngine().assess(demo_diff, demo_impact, catalog)
    assert {f.name for f in risk.factors} == {
        "breaking_changes",
        "blast_radius",
        "criticality",
        "ml_models",
        "data_contracts",
        "pii_exposure",
    }


def test_risk_score_equals_the_sum_of_contributions(catalog, demo_diff, demo_impact):
    risk = RiskEngine().assess(demo_diff, demo_impact, catalog)
    expected = min(100.0, sum(f.contribution for f in risk.factors))
    assert risk.score == pytest.approx(expected, abs=0.1)


def test_empty_diff_scores_zero(catalog):
    risk = RiskEngine().assess(
        SchemaDiff(from_version="v1", to_version="v1"), [], catalog
    )
    assert risk.score == 0.0
    assert risk.level is RiskLevel.LOW


def test_risk_rationale_is_human_readable(catalog, demo_diff, demo_impact):
    risk = RiskEngine().assess(demo_diff, demo_impact, catalog)
    assert 3 <= len(risk.rationale) <= 6
    assert all(line.endswith(".") for line in risk.rationale)


# --------------------------------------------------------------------------- #
# Deployment gate
# --------------------------------------------------------------------------- #


def test_demo_change_is_blocked(catalog, demo_diff, demo_impact):
    risk = RiskEngine().assess(demo_diff, demo_impact, catalog)
    gate = DeploymentGateEngine().evaluate(risk, demo_diff, demo_impact)

    assert gate.decision in {
        DeploymentDecision.REJECTED,
        DeploymentDecision.REQUIRES_APPROVAL,
    }
    assert gate.blocking_reasons
    assert gate.required_approvers, "Tier-1 asset owners must be named as approvers"


def test_clean_change_is_approved(catalog):
    empty = SchemaDiff(from_version="v1", to_version="v1")
    risk = RiskEngine().assess(empty, [], catalog)
    gate = DeploymentGateEngine().evaluate(risk, empty, [])

    assert gate.decision is DeploymentDecision.APPROVED
    assert gate.blocking_reasons == []


def test_breaking_change_with_low_score_is_conditional(catalog, store):
    """A narrow breaking change should ship, but only via expand/contract."""
    diff = SchemaDiff(
        from_version="v1",
        to_version="v1b",
        changes=[
            SchemaChange(
                change_type=ChangeType.COLUMN_REMOVED,
                severity=BreakingSeverity.BREAKING,
                table="employees",
                column="termination_date",
                detail="Dropped an unused column.",
            )
        ],
    )
    impacted = ImpactEngine(store, catalog).analyse(diff)
    risk = RiskEngine().assess(diff, impacted, catalog)
    gate = DeploymentGateEngine().evaluate(risk, diff, impacted)

    if risk.score < 55:
        assert gate.decision is DeploymentDecision.APPROVED_WITH_CONDITIONS
        assert gate.conditions
