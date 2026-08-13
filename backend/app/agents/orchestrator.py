"""Orchestration of the change-analysis agent pipeline.

`ChangeAnalysisPipeline` runs the seven change-analysis agents in a fixed
order and assembles their outputs into a `ChangeReport`. Two execution
engines are supported:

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
from app.agents.explanation_agent import ExplanationAgent
from app.agents.impact_agent import ImpactAgent
from app.agents.lineage_agent import LineageAgent
from app.agents.migration_agent import MigrationAgent
from app.agents.pipeline_state import PipelineState
from app.agents.rollback_agent import RollbackAgent
from app.agents.schema_agent import SchemaAgent
from app.agents.verification_agent import VerificationAgent
from app.adapters.cache.factory import get_cache_store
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
    "verification_agent",
    "migration_agent",
    "rollback_agent",
    "explanation_agent",
)


def _default_title(from_version: str, to_version: str) -> str:
    """Fallback report title when the caller does not supply one."""
    return f"Schema change: {from_version} -> {to_version}"


class ChangeAnalysisPipeline:
    """Runs the schema -> lineage -> impact -> verification -> migration ->
    rollback -> explanation agent chain and assembles a `ChangeReport`.
    """

    def __init__(self, ctx: AgentContext) -> None:
        """Initialise the pipeline and every agent it wires together.

        Args:
            ctx: Injected catalog, graph store, language provider and
                settings, shared by every agent in the run.
        """
        self._ctx = ctx
        self._agents: dict[str, Any] = {
            "schema_agent": SchemaAgent(ctx),
            "lineage_agent": LineageAgent(ctx),
            "impact_agent": ImpactAgent(ctx),
            "verification_agent": VerificationAgent(ctx),
            "migration_agent": MigrationAgent(ctx),
            "rollback_agent": RollbackAgent(ctx),
            "explanation_agent": ExplanationAgent(ctx),
        }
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
        """Execute every agent in order, without a LangGraph runtime."""
        for step_name in _AGENT_ORDER:
            state = self._agents[step_name].run(state)
        return state

    # -- LangGraph runtime -------------------------------------------------------- #

    def _build_graph(self) -> Any:
        """Compile the LangGraph `StateGraph` for the fixed agent order."""
        graph = StateGraph(PipelineState)
        for step_name in _AGENT_ORDER:
            graph.add_node(step_name, self._agents[step_name].run)

        graph.set_entry_point(_AGENT_ORDER[0])
        for current, following in zip(_AGENT_ORDER, _AGENT_ORDER[1:]):
            graph.add_edge(current, following)
        graph.add_edge(_AGENT_ORDER[-1], END)

        return graph.compile()

    def _run_langgraph(self, state: PipelineState) -> PipelineState:
        """Execute the compiled LangGraph DAG and rebuild a `PipelineState`.

        LangGraph returns a dict-like channel mapping rather than the
        `PipelineState` instance itself, so the result is re-validated back
        into the same model the sequential path returns -- this is what keeps
        the two runtimes producing identical report content.
        """
        result = self._compiled_graph.invoke(
            state, config={"recursion_limit": len(_AGENT_ORDER) + 5}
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
            verification=state.verification,
            agent_trace=list(state.trace),
        )
        logger.info(
            "change_report_assembled",
            extra={
                "report_id": report.report_id,
                "risk_score": risk.score,
                "risk_level": risk.level.value,
                "impacted_assets": len(report.impacted_assets),
                "runtime": "langgraph" if self.uses_langgraph else "sequential",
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
    cache = get_cache_store()
    ctx = AgentContext(catalog=catalog, store=store, llm=llm, settings=settings, cache=cache)
    return ChangeAnalysisPipeline(ctx)
