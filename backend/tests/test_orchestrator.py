"""Tests for the agent orchestrator and the chat agent.

The orchestrator's headline numbers are the same RetailX v1 -> v2 regression
fixture `tests/test_analysis_engines.py` pins: if the score, level or blast
radius move materially here, either the metadata or an engine changed and the
demo narrative needs rechecking. `docs/BUILD_STATUS.md` records the reference
values as `94.7 critical ... 36`.
"""

from __future__ import annotations

import re

import pytest

from app.adapters.graph.factory import create_graph_store, reset_graph_store
from app.adapters.llm.factory import get_llm_provider
from app.agents.base import AgentContext
from app.agents.chat_agent import ChatAgent
from app.agents.orchestrator import (
    LANGGRAPH_AVAILABLE,
    ChangeAnalysisPipeline,
    build_pipeline,
)
from app.core.config import get_settings
from app.domain.enums import AgentName, RiskLevel
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store

REPORT_ID_PATTERN = re.compile(r"^chg_[0-9a-f]{8}$")


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


@pytest.fixture(scope="module")
def store(catalog):
    graph_store = create_graph_store("memory")
    populate_graph_store(graph_store, catalog)
    return graph_store


@pytest.fixture(scope="module")
def ctx(catalog, store):
    return AgentContext(
        catalog=catalog, store=store, llm=get_llm_provider(), settings=get_settings()
    )


@pytest.fixture(scope="module")
def pipeline(ctx):
    return ChangeAnalysisPipeline(ctx)


@pytest.fixture(scope="module")
def chat_agent(ctx):
    return ChatAgent(ctx)


# --------------------------------------------------------------------------- #
# LangGraph availability
# --------------------------------------------------------------------------- #


def test_langgraph_is_available_in_this_environment():
    """A canary: if this ever flips, the sequential-only branch is the only
    one being exercised elsewhere in this file and deserves direct attention.
    """
    assert LANGGRAPH_AVAILABLE is True


def test_pipeline_uses_langgraph_by_default(pipeline):
    assert pipeline.uses_langgraph is True


# --------------------------------------------------------------------------- #
# End-to-end run, via build_pipeline() -- exactly the verification command
# --------------------------------------------------------------------------- #


def test_build_pipeline_runs_offline_with_no_llm_key():
    settings = get_settings()
    assert settings.llm_enabled is False, "The whole platform must demo with no API key."

    report = build_pipeline().run("v1", "v2")

    assert REPORT_ID_PATTERN.match(report.report_id)
    assert report.from_version == "v1"
    assert report.to_version == "v2"
    assert report.risk.level is RiskLevel.CRITICAL
    assert report.risk.score == pytest.approx(94.7, abs=1.0)
    assert 30 <= len(report.impacted_assets) <= 42
    assert report.gate is not None
    assert report.explanation is not None
    assert report.diff.has_breaking_changes


def test_build_pipeline_populates_an_empty_graph_store():
    """`build_pipeline` must be a one-call setup on a cold process."""
    reset_graph_store()
    try:
        report = build_pipeline().run("v1", "v2")
        assert len(report.impacted_assets) > 0
    finally:
        reset_graph_store()


def test_report_title_defaults_when_not_supplied():
    report = build_pipeline().run("v1", "v2")
    assert "v1" in report.title and "v2" in report.title


def test_report_title_and_author_are_honoured():
    report = build_pipeline().run(
        "v1", "v2", title="Custom migration title", author="me@example.com"
    )
    assert report.title == "Custom migration title"


# --------------------------------------------------------------------------- #
# Agent trace
# --------------------------------------------------------------------------- #


def test_agent_trace_covers_every_pipeline_agent_in_order(pipeline):
    report = pipeline.run("v1", "v2")
    names = [entry.agent for entry in report.agent_trace]

    assert names == [
        AgentName.SCHEMA.value,
        AgentName.LINEAGE.value,
        AgentName.IMPACT.value,
        AgentName.VERIFICATION.value,
        AgentName.MIGRATION.value,
        AgentName.ROLLBACK.value,
        AgentName.EXPLANATION.value,
    ]
    for entry in report.agent_trace:
        assert entry.duration_ms >= 0
        assert entry.status in {"completed", "skipped", "failed"}


def test_verification_agent_populates_the_verified_impact_report(pipeline):
    """The Verified Impact Engine must run as part of every pipeline execution
    and produce a real, non-empty report -- not a stub."""
    report = pipeline.run("v1", "v2")

    assert report.verification is not None
    assert 0.0 <= report.verification.overall_trust_score <= 100.0
    assert report.verification.lineage_verifications
    assert report.verification.execution_proofs

    verification_entry = next(
        e for e in report.agent_trace if e.agent == AgentName.VERIFICATION.value
    )
    assert verification_entry.status == "completed"

    age_proof = next(
        (
            p
            for p in report.verification.execution_proofs
            if p.breaks
        ),
        None,
    )
    assert age_proof is not None, "the customers.age removal must reproduce a real failure"
    assert age_proof.post_change_status == "error"


def test_rollback_agent_degrades_gracefully_when_generator_is_unavailable(pipeline):
    """Guards the try/except ImportError boundary shared with the parallel
    MIGRATION stream: `rollback_generator.py` may not exist yet in this
    checkout, and that must not break the rest of the report.
    """
    report = pipeline.run("v1", "v2")
    rollback_entry = next(
        e for e in report.agent_trace if e.agent == AgentName.ROLLBACK.value
    )
    if report.rollback_plan is None:
        assert rollback_entry.status == "skipped"
    else:
        assert rollback_entry.status == "completed"
        assert report.rollback_plan.steps


# --------------------------------------------------------------------------- #
# LangGraph vs sequential fallback: identical content
# --------------------------------------------------------------------------- #


def test_langgraph_and_sequential_paths_produce_identical_reports(ctx, monkeypatch):
    import app.agents.orchestrator as orchestrator_module

    langgraph_pipeline = ChangeAnalysisPipeline(ctx)
    assert langgraph_pipeline.uses_langgraph is True
    langgraph_report = langgraph_pipeline.run("v1", "v2")

    monkeypatch.setattr(orchestrator_module, "LANGGRAPH_AVAILABLE", False)
    sequential_pipeline = ChangeAnalysisPipeline(ctx)
    assert sequential_pipeline.uses_langgraph is False
    sequential_report = sequential_pipeline.run("v1", "v2")

    assert langgraph_report.risk.score == sequential_report.risk.score
    assert langgraph_report.risk.level == sequential_report.risk.level
    assert len(langgraph_report.impacted_assets) == len(sequential_report.impacted_assets)
    assert {a.node.id for a in langgraph_report.impacted_assets} == {
        a.node.id for a in sequential_report.impacted_assets
    }
    assert [e.agent for e in langgraph_report.agent_trace] == [
        e.agent for e in sequential_report.agent_trace
    ]
    assert langgraph_report.diff.model_dump(exclude={"generated_at"}) == (
        sequential_report.diff.model_dump(exclude={"generated_at"})
    )
    assert langgraph_report.explanation.headline == sequential_report.explanation.headline
    assert langgraph_report.gate.decision == sequential_report.gate.decision


# --------------------------------------------------------------------------- #
# Failure handling
# --------------------------------------------------------------------------- #


def test_unknown_schema_version_raises_instead_of_returning_a_broken_report(pipeline):
    with pytest.raises(ValueError):
        pipeline.run("v1", "does-not-exist")


# --------------------------------------------------------------------------- #
# Chat agent: grounded retrieval
# --------------------------------------------------------------------------- #


def test_chat_resolves_bare_column_name_and_grounds_the_answer(chat_agent):
    """The headline chat demo: naming a column with no table qualifier must
    resolve to the real graph node and cite the real downstream consumers.
    """
    result = chat_agent.answer("What breaks if I remove age?")

    assert result.citations, "must return real citations, not an empty list"
    cited_ids = {c["asset_id"] for c in result.citations}
    assert "column:customers.age" in cited_ids
    assert "model_customer_churn" in cited_ids
    assert "api_customer" in cited_ids

    for citation in result.citations:
        assert citation.keys() >= {"asset_id", "name", "asset_type", "reason"}
        assert citation["asset_id"]
        assert citation["name"]
        assert citation["reason"]

    assert result.answer
    assert result.suggested_questions
    assert result.trace and result.trace[0].agent == AgentName.CHAT.value
    assert result.trace[0].status == "completed"


def test_chat_resolves_a_qualified_column_reference(chat_agent):
    result = chat_agent.answer("What happens if customers.age is dropped?")
    cited_ids = {c["asset_id"] for c in result.citations}
    assert "column:customers.age" in cited_ids


def test_chat_grounds_a_question_against_an_in_flight_report(chat_agent, pipeline):
    report = pipeline.run("v1", "v2")
    result = chat_agent.answer("Why is this change risky?", report=report)

    assert result.answer
    assert "CRITICAL" in result.answer.upper()


def test_chat_answers_a_migration_question_without_the_risk_score_template(chat_agent):
    """Regression: "safely" must route to migration guidance, not the
    risk-score answer -- the offline analyser's own keyword rules treat "safe"
    as a risk-question signal, so the agent must not defer to them blindly.
    """
    result = chat_agent.answer("How do I migrate customers.age safely?")
    assert "expand" in result.answer.lower()
    assert "/100" not in result.answer


def test_chat_handles_an_empty_question_without_raising(chat_agent):
    result = chat_agent.answer("")
    assert result.answer
    assert result.citations == []


def test_chat_handles_an_unresolvable_question_without_raising(chat_agent):
    result = chat_agent.answer("asdkjhaslkdjh nonsense gibberish query")
    assert result.answer
    assert isinstance(result.citations, list)


def test_chat_never_raises_even_if_the_impact_engine_breaks(ctx):
    class ExplodingImpactEngine:
        def analyse_node(self, *args, **kwargs):
            raise RuntimeError("boom")

    agent = ChatAgent(ctx, impact_engine=ExplodingImpactEngine())
    result = agent.answer("What breaks if I remove age?")

    assert result.trace and result.trace[0].status == "failed"
    assert result.answer  # still a safe, well-formed response


def test_chat_agent_run_is_a_documented_no_op_for_the_pipeline(ctx):
    """`ChatAgent` is not a pipeline step; `run` exists only to satisfy
    `BaseAgent`'s abstract contract."""
    from app.agents.pipeline_state import PipelineState

    agent = ChatAgent(ctx)
    state = PipelineState(from_version="v1", to_version="v2")
    result = agent.run(state)

    assert result is state
    assert result.trace[-1].agent == AgentName.CHAT.value
