"""The pipeline's routing decision, and the two stages behind it.

The claim this iteration makes is that the pipeline stopped being a fixed
chain: a change is scored, and what runs next depends on the score. These
tests pin that -- both that the branch exists and that it is deterministic,
because a route decided by a model would make the same change take different
paths on different runs, and the report would stop being evidence.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.adapters.graph.factory import get_graph_store
from app.agents.base import AgentContext
from app.agents.critique import MAX_REWRITES, CritiqueAgent
from app.agents.investigator import MAX_INVESTIGATION_STEPS, InvestigatorAgent
from app.agents.orchestrator import (
    _DEEP_ONLY,
    _PRE_ROUTE,
    ChangeAnalysisPipeline,
    route_for,
)
from app.agents.pipeline_state import PipelineState
from app.core.config import get_settings
from app.domain.enums import AgentName, RiskLevel
from app.domain.models import RiskAssessment
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store


@pytest.fixture(scope="module")
def ctx() -> AgentContext:
    catalog = get_catalog()
    store = get_graph_store()
    populate_graph_store(store, catalog)
    from app.adapters.llm.factory import create_llm_provider

    return AgentContext(
        catalog=catalog,
        store=store,
        llm=create_llm_provider("offline"),
        settings=get_settings(),
    )


def _state_scoring(score: float) -> PipelineState:
    state = PipelineState(from_version="v1", to_version="v2")
    state.risk = RiskAssessment(
        score=score,
        level=RiskLevel.CRITICAL if score > 70 else RiskLevel.LOW,
        factors=[],
        confidence=1.0,
        rationale=[],
    )
    return state


class TestTheRoutingDecision:
    @pytest.mark.parametrize(
        ("score", "expected"),
        [(0.0, "standard"), (69.9, "standard"), (70.0, "standard"), (70.1, "deep"), (94.7, "deep")],
    )
    def test_the_threshold_decides(self, score: float, expected: str) -> None:
        assert route_for(_state_scoring(score), 70.0) == expected

    def test_an_unscored_change_takes_the_safe_route(self) -> None:
        """No score means nothing to route on; do the cheap thing."""
        assert route_for(PipelineState(from_version="v1", to_version="v2"), 70.0) == "standard"

    def test_routing_is_deterministic(self) -> None:
        """The same change must take the same path every time.

        This is why the route is a threshold rather than a model decision: a
        report that could have gone either way is not evidence of anything.
        """
        state = _state_scoring(94.7)
        assert len({route_for(state, 70.0) for _ in range(20)}) == 1

    def test_the_threshold_is_configurable(self) -> None:
        state = _state_scoring(50.0)
        assert route_for(state, 70.0) == "standard"
        assert route_for(state, 40.0) == "deep"


class TestTheBranchIsRealAtRuntime:
    def test_a_high_risk_change_takes_the_deep_route(self, ctx: AgentContext) -> None:
        report = ChangeAnalysisPipeline(ctx).run("v1", "v2")
        names = [entry.agent for entry in report.agent_trace]

        assert AgentName.INVESTIGATOR.value in names
        assert AgentName.CRITIQUE.value in names

    def test_an_identical_pair_skips_the_deep_stages(self, ctx: AgentContext) -> None:
        """A change with nothing in it must not cost a deep analysis."""
        report = ChangeAnalysisPipeline(ctx).run("v2", "v2")
        names = [entry.agent for entry in report.agent_trace]

        assert AgentName.INVESTIGATOR.value not in names
        assert AgentName.CRITIQUE.value not in names
        for skipped in _DEEP_ONLY:
            assert skipped not in names

    def test_both_routes_still_run_the_scoring_stages(self, ctx: AgentContext) -> None:
        """Whatever the route, the deterministic core always runs."""
        for pair in (("v1", "v2"), ("v2", "v2")):
            report = ChangeAnalysisPipeline(ctx).run(*pair)
            names = [entry.agent for entry in report.agent_trace]
            for required in _PRE_ROUTE:
                assert required in names, f"{required} missing for {pair}"

    def test_the_reference_numbers_are_unchanged(self, ctx: AgentContext) -> None:
        """Routing must not have moved a single figure."""
        report = ChangeAnalysisPipeline(ctx).run("v1", "v2")

        assert report.risk.score == 94.7
        assert report.risk.level.value == "critical"
        assert report.gate.decision.value == "rejected"
        assert len(report.impacted_assets) == 36


class TestTheDeepStagesAreBounded:
    """Both new stages make their own decisions, so both need a stop."""

    def test_the_investigator_has_a_step_ceiling(self) -> None:
        assert MAX_INVESTIGATION_STEPS > 0

    def test_the_critique_allows_one_rewrite(self) -> None:
        assert MAX_REWRITES == 1

    def test_the_investigator_skips_without_tool_support(self, ctx: AgentContext) -> None:
        """Offline cannot investigate; it must say so, not invent a pass."""
        state = _state_scoring(94.7)
        InvestigatorAgent(ctx).run(state)

        assert state.investigation is not None
        assert "skipped" in state.investigation.lower()

    def test_the_investigator_cannot_move_the_score(self, ctx: AgentContext) -> None:
        """The central invariant: the model narrates, the engines score."""
        state = _state_scoring(94.7)
        before = state.risk.score

        InvestigatorAgent(ctx).run(state)

        assert state.risk.score == before

    def test_the_critique_skips_when_there_is_nothing_to_review(
        self, ctx: AgentContext
    ) -> None:
        state = _state_scoring(94.7)
        CritiqueAgent(ctx).run(state)

        assert state.rewrites == 0

    def test_a_failing_reviewer_defaults_to_shipping(self, ctx: AgentContext) -> None:
        """An unreachable reviewer must not block or loop a report."""

        class Broken:
            name = "broken"
            supports_tools = False

            def complete(self, *args: Any, **kwargs: Any) -> Any:
                raise RuntimeError("reviewer is down")

            def health(self) -> dict[str, object]:
                return {"healthy": False}

        broken_ctx = AgentContext(
            catalog=ctx.catalog, store=ctx.store, llm=Broken(), settings=ctx.settings
        )
        report = ChangeAnalysisPipeline(broken_ctx).run("v1", "v2")

        assert report.risk.score == 94.7
        assert report.explanation is not None


class TestTheReportedRouteMatchesTheRouteTaken:
    """Regression guard for a label that disagreed with reality.

    `route` was read off the pipeline state, but the LangGraph routing
    function is not a node, so its assignment did not survive in the graph's
    channel: a run that took the deep path reported `standard`. A label that
    contradicts the trace beside it is worse than no label.
    """

    @pytest.mark.parametrize(
        ("pair", "expected"), [(("v1", "v2"), "deep"), (("v2", "v2"), "standard")]
    )
    def test_route_matches_the_stages_that_ran(
        self, ctx: AgentContext, pair: tuple[str, str], expected: str
    ) -> None:
        report = ChangeAnalysisPipeline(ctx).run(*pair)
        stages = [entry.agent for entry in report.agent_trace]
        deep_ran = AgentName.CRITIQUE.value in stages

        assert report.route == expected
        assert (report.route == "deep") is deep_ran

    def test_investigation_is_only_present_on_the_deep_route(
        self, ctx: AgentContext
    ) -> None:
        assert ChangeAnalysisPipeline(ctx).run("v2", "v2").investigation is None
