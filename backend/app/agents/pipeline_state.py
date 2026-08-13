"""Mutable state carried through the change-analysis agent graph.

One object flows from the schema agent to the explanation agent, accumulating
deterministic artefacts (diff, impacted assets, risk, plans) plus an execution
trace. It is a Pydantic model rather than a dataclass so LangGraph can use it as
a state schema and so the whole run can be serialised for debugging.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import (
    AgentTraceEntry,
    AIExplanation,
    DeploymentGate,
    ImpactedAsset,
    LineageGraph,
    MigrationPlan,
    RiskAssessment,
    RollbackPlan,
    SchemaDiff,
    VerificationReport,
)


class PipelineState(BaseModel):
    """Everything one pipeline run knows, at any point in the run.

    Attributes:
        from_version: Schema version currently live in production.
        to_version: Proposed schema version.
        title: Human title for the resulting change report.
        author: Who requested the analysis.
        diff: Output of the schema agent.
        impacted: Output of the lineage agent, sorted most severe first.
        lineage: Subgraph reachable from the changed columns.
        risk: Output of the impact agent's risk engine.
        verification: Output of the verification agent's Verified Impact
            Engine -- shadow lineage detection plus executable proof.
        migration: Output of the migration agent, `None` when unavailable.
        rollback: Output of the rollback agent, `None` when unavailable.
        explanation: Output of the explanation agent.
        gate: Deployment verdict computed alongside the risk assessment.
        trace: One entry per agent execution, in execution order.
        errors: Non-fatal failures; the run continues and reports them.
        narratives: Per-agent narrative JSON, keyed by agent name. Enrichment
            only -- never a source of numbers, SQL or asset lists.
    """

    model_config = ConfigDict(validate_assignment=False, arbitrary_types_allowed=True)

    from_version: str
    to_version: str
    title: str | None = None
    author: str | None = None
    diff: SchemaDiff | None = None
    impacted: list[ImpactedAsset] = Field(default_factory=list)
    lineage: LineageGraph | None = None
    risk: RiskAssessment | None = None
    verification: VerificationReport | None = None
    migration: MigrationPlan | None = None
    rollback: RollbackPlan | None = None
    explanation: AIExplanation | None = None
    gate: DeploymentGate | None = None
    trace: list[AgentTraceEntry] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    narratives: dict[str, dict[str, Any]] = Field(default_factory=dict)

    def narrative(self, agent: str) -> dict[str, Any]:
        """Return the narrative recorded by `agent`, or an empty mapping."""
        return self.narratives.get(agent, {})
