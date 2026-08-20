"""Orchestration of the change-analysis agent pipeline.

`ChangeAnalysisPipeline` runs the six change-analysis agents in a fixed order
and assembles their outputs into a `ChangeReport`. Two execution engines are
supported:

* **LangGraph** (`StateGraph`), used automatically when the `langgraph`
  package is importable. This is the "real" DAG runtime the platform is built
  around and is what production runs on.
* **Sequential fallback**, a plain Python loop over the same agent instances
  in the same order, used when `langgraph` is not installed.

Both paths execute the identical agents in the identical order against the
identical `PipelineState`, so they produce identical `ChangeReport` content
(modulo timing fields and the report id, which are never meant to be stable
across runs). This is what makes the platform safe to demo on a machine where
`langgraph` failed to install: the feature does not degrade, only the runtime
that executes it does.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.agents.base import AgentContext
from app.agents.critique import CritiqueAgent
from app.agents.explanation_agent import ExplanationStep
from app.agents.impact_agent import ImpactStep
from app.agents.investigator import InvestigatorAgent
from app.agents.lineage_agent import LineageStep
from app.agents.migration_agent import MigrationStep
from app.agents.pipeline_state import PipelineState
from app.agents.rollback_agent import RollbackStep
from app.agents.schema_agent import SchemaStep
from app.adapters.graph.factory import get_graph_store
from app.adapters.llm.factory import get_llm_provider
from app.core.config import get_settings
from app.core.logging import get_logger
from app.domain.models import ChangeReport, LineageGraph, RiskAssessment
from app.domain.enums import RiskLevel
from app.services.catalog import get_catalog
from app.services.graph_builder import populate_graph_store

logger = get_logger(__name__)

try:  # pragma: no cover - exercised by whichever environment runs the tests
    from langgraph.graph import END, StateGraph

    LANGGRAPH_AVAILABLE = True
except ImportError:  # pragma: no cover
    StateGraph = None  # type: ignore[assignment, misc]
    END = None  # type: ignore[assignment]
    LANGGRAPH_AVAILABLE = False

#: Fixed execution order shared by both runtimes. Names match `AgentName`
#: values rather than the shorter `PipelineState` field names (`lineage`,
#: `migration`, `rollback`, `explanation`) deliberately: LangGraph forbids a
#: node name that collides with a key of its state schema.
_AGENT_ORDER: tuple[str, ...] = (
    "schema_agent",
    "lineage_agent",
    "impact_agent",
    "migration_agent",
    "rollback_agent",
    "explanation_agent",
)

#: Stages that run for every change, before the routing decision.
_PRE_ROUTE: tuple[str, ...] = ("schema_agent", "lineage_agent", "impact_agent")

#: Stages that run only when the change scores above the threshold. A trivial
#: change does not need a migration plan, a rollback plan, an investigation or
#: a critique -- producing them anyway is cost and noise, and a report that
#: treats an added nullable column like a dropped primary key teaches its
#: readers to ignore it.
_DEEP_ONLY: tuple[str, ...] = (
    "investigator_agent",
    "migration_agent",
    "rollback_agent",
)

#: The final stages of each route.
_DEEP_TAIL: tuple[str, ...] = ("explanation_agent", "critique_agent")
_STANDARD_TAIL: tuple[str, ...] = ("explanation_agent",)


def route_for(state: PipelineState, threshold: float) -> str:
    """Decide which route a scored change takes.

    Deliberately a threshold on a number the risk engine already computed,
    not a model decision. Routing must be reproducible: the same change has to
    take the same path on every run, or the report stops being evidence. An
    `if` here is the honest implementation, and calling it anything grander
    would be the pretence this platform exists to argue against.

    Args:
        state: Pipeline state carrying a computed `risk`.
        threshold: Score above which the deep route runs.

    Returns:
        `"deep"` or `"standard"`.
    """
    if state.risk is None:
        return "standard"
    return "deep" if state.risk.score > threshold else "standard"


def _default_title(from_version: str, to_version: str) -> str:
    """Fallback report title when the caller does not supply one."""
    return f"Schema change: {from_version} -> {to_version}"


class ChangeAnalysisPipeline:
    """Runs the schema -> lineage -> impact -> migration -> rollback ->
    explanation agent chain and assembles a `ChangeReport`.
    """

    def __init__(self, ctx: AgentContext) -> None:
        """Initialise the pipeline and every agent it wires together.

        Args:
            ctx: Injected catalog, graph store, language provider and
                settings, shared by every agent in the run.
        """
        self._ctx = ctx
        self._agents: dict[str, Any] = {
            "schema_agent": SchemaStep(ctx),
            "lineage_agent": LineageStep(ctx),
            "impact_agent": ImpactStep(ctx),
            "investigator_agent": InvestigatorAgent(ctx),
            "migration_agent": MigrationStep(ctx),
            "rollback_agent": RollbackStep(ctx),
            "explanation_agent": ExplanationStep(ctx),
            "critique_agent": CritiqueAgent(ctx),
        }
        self._threshold = ctx.settings.deep_analysis_threshold
        self._compiled_graph = self._build_graph() if LANGGRAPH_AVAILABLE else None

    @property
    def uses_langgraph(self) -> bool:
        """Whether this pipeline instance runs on the LangGraph DAG runtime."""
        return self._compiled_graph is not None

    # -- public API ----------------------------------------------------------- #

    def run(
        self,
        from_version: str,
        to_version: str,
        *,
        title: str | None = None,
        author: str | None = None,
    ) -> ChangeReport:
        """Run the full change-analysis pipeline and return the report.

        Args:
            from_version: Schema version currently live in production.
            to_version: Proposed schema version.
            title: Human title for the resulting change report. Defaults to a
                generated one naming the two versions.
            author: Who requested the analysis. Not part of `ChangeReport`
                itself (persistence layers attach it separately) but recorded
                on the pipeline state for callers that inspect it.

        Returns:
            A fully-assembled `ChangeReport`, including the agent trace. A
            failure inside any single agent degrades that section of the
            report (see `BaseAgent._step`) rather than raising -- the only
            things that can raise `run` itself are a missing schema version or
            a fundamentally broken catalog, which the schema agent surfaces
            through its own trace entry and `state.errors`.
        """
        state = PipelineState(
            from_version=from_version,
            to_version=to_version,
            title=title,
            author=author,
        )

        if self._compiled_graph is not None:
            state = self._run_langgraph(state)
        else:
            state = self._run_sequential(state)

        return self._assemble_report(state)

    # -- sequential fallback ---------------------------------------------------- #

    def _run_sequential(self, state: PipelineState) -> PipelineState:
        """Execute the routed stages in order, without a LangGraph runtime.

        Mirrors the LangGraph path exactly, including the branch, so the two
        runtimes keep producing identical reports.
        """
        for step_name in _PRE_ROUTE:
            state = self._agents[step_name].run(state)

        state.route = route_for(state, self._threshold)
        tail = _DEEP_TAIL if state.route == "deep" else _STANDARD_TAIL
        remaining = (_DEEP_ONLY + tail) if state.route == "deep" else tail

        for step_name in remaining:
            state = self._agents[step_name].run(state)
        return state

    # -- LangGraph runtime -------------------------------------------------------- #

    def _build_graph(self) -> Any:
        """Compile the `StateGraph`, including the conditional edge.

        This is where the routing actually lives in the production runtime: a
        real branch in the graph, not a linear chain of unconditional edges.
        """
        graph = StateGraph(PipelineState)
        for step_name in self._agents:
            graph.add_node(step_name, self._agents[step_name].run)

        graph.set_entry_point(_PRE_ROUTE[0])
        for current, following in zip(_PRE_ROUTE, _PRE_ROUTE[1:]):
            graph.add_edge(current, following)

        def _route(state: PipelineState) -> str:
            """Decide the route from the state's score.

            Called at both branch points. Recomputes rather than reading a
            stored value, because a routing function is not a node and its
            mutations are not guaranteed to persist in the graph's channel --
            and because the decision is deterministic, so recomputing costs
            nothing and cannot disagree with itself.
            """
            decision = route_for(state, self._threshold)
            state.route = decision
            return decision

        graph.add_conditional_edges(
            _PRE_ROUTE[-1],
            _route,
            {"deep": _DEEP_ONLY[0], "standard": _STANDARD_TAIL[0]},
        )

        # The explanation stage is shared by both routes, so it cannot simply
        # be chained into the deep sequence: an unconditional edge from it to
        # the critique would pull every standard run through the critique too.
        # It gets its own branch instead.
        deep_prefix = _DEEP_ONLY + ("explanation_agent",)
        for current, following in zip(deep_prefix, deep_prefix[1:]):
            graph.add_edge(current, following)

        graph.add_conditional_edges(
            "explanation_agent",
            _route,
            {"deep": "critique_agent", "standard": END},
        )
        graph.add_edge("critique_agent", END)

        return graph.compile()

    def _run_langgraph(self, state: PipelineState) -> PipelineState:
        """Execute the compiled LangGraph DAG and rebuild a `PipelineState`.

        LangGraph returns a dict-like channel mapping rather than the
        `PipelineState` instance itself, so the result is re-validated back
        into the same model the sequential path returns -- this is what keeps
        the two runtimes producing identical report content.
        """
        result = self._compiled_graph.invoke(
            state, config={"recursion_limit": len(self._agents) + 5}
        )
        if isinstance(result, PipelineState):
            return result
        return PipelineState.model_validate(dict(result))

    # -- report assembly ---------------------------------------------------------- #

    def _assemble_report(self, state: PipelineState) -> ChangeReport:
        """Build the final `ChangeReport` from a completed pipeline run."""
        if state.diff is None:
            # The schema agent failed outright (e.g. an unknown version name).
            # Surface a minimal, well-formed report rather than raising, so a
            # single bad request cannot take down a batch of analyses.
            logger.error(
                "change_analysis_incomplete",
                extra={"errors": state.errors, "from": state.from_version, "to": state.to_version},
            )
            raise ValueError(
                f"Change analysis could not compute a schema diff for "
                f"{state.from_version} -> {state.to_version}: {'; '.join(state.errors) or 'unknown error'}"
            )

        risk = state.risk or RiskAssessment(
            score=0.0,
            level=RiskLevel.LOW,
            factors=[],
            confidence=0.0,
            rationale=["Risk assessment could not be computed for this change."],
        )

        report_id = f"chg_{uuid.uuid4().hex[:8]}"
        title = state.title or _default_title(state.from_version, state.to_version)

        report = ChangeReport(
            report_id=report_id,
            title=title,
            from_version=state.from_version,
            to_version=state.to_version,
            diff=state.diff,
            impacted_assets=state.impacted,
            lineage=state.lineage or LineageGraph(),
            risk=risk,
            migration_plan=state.migration,
            rollback_plan=state.rollback,
            explanation=state.explanation,
            gate=state.gate,
            agent_trace=list(state.trace),
            # Recomputed rather than read off the state: the LangGraph routing
            # function is not a node, so its assignment to `state.route` is not
            # guaranteed to survive in the graph's channel. The decision is a
            # pure function of the score, so deriving it here cannot disagree
            # with the path that actually ran.
            route=route_for(state, self._threshold),
            investigation=state.investigation,
        )
        logger.info(
            "change_report_assembled",
            extra={
                "report_id": report.report_id,
                "risk_score": risk.score,
                "risk_level": risk.level.value,
                "impacted_assets": len(report.impacted_assets),
                "runtime": "langgraph" if self.uses_langgraph else "sequential",
                "route": report.route,
            },
        )
        return report


def build_pipeline() -> ChangeAnalysisPipeline:
    """Wire the process-wide catalog, graph store and LLM provider singletons
    into a fresh `ChangeAnalysisPipeline`.

    The graph store is populated from the catalog on first use (it is empty
    on a cold process and cheap to rebuild -- see `populate_graph_store`),
    so this function alone is enough to run a full analysis with zero setup.

    Returns:
        A `ChangeAnalysisPipeline` ready to `run()`.
    """
    settings = get_settings()
    catalog = get_catalog()
    store = get_graph_store()

    health = store.health()
    if not health.get("nodes"):
        populate_graph_store(store, catalog)

    llm = get_llm_provider()
    ctx = AgentContext(catalog=catalog, store=store, llm=llm, settings=settings)
    return ChangeAnalysisPipeline(ctx)
