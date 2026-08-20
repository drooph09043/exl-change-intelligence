"""Change-report DTOs (CONTRACTS.md §2.5 and §2.6).

Two domain values are Python ``@property`` computations that Pydantic would not
serialise -- `RiskFactor.contribution` and `RiskAssessment.deployment_confidence`
-- and the frontend declares both as required fields. The DTOs below materialise
them, and `ChangeReportResponse.from_domain` is the single place a domain
`ChangeReport` becomes wire JSON.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import RiskLevel
from app.domain.models import (
    AgentTraceEntry,
    AIExplanation,
    ChangeReport,
    DeploymentGate,
    ImpactedAsset,
    LineageGraph,
    MigrationPlan,
    RiskAssessment,
    RiskFactor,
    RollbackPlan,
)
from app.schemas.schema import SchemaDiffResponse

__all__ = [
    "AnalyzeChangeRequest",
    "ChangeReportResponse",
    "ChangeSummary",
    "PlanGenerateRequest",
    "RiskAssessmentResponse",
    "RiskFactorResponse",
]


# --------------------------------------------------------------------------- #
# Risk
# --------------------------------------------------------------------------- #


class RiskFactorResponse(BaseModel):
    """One weighted contribution to the overall risk score.

    Attributes:
        name: Stable factor identifier, e.g. ``breaking_changes``.
        description: Human-readable explanation of what was measured.
        raw_value: The measured quantity before normalisation.
        normalized: `raw_value` scaled to 0-1.
        weight: Configured weight of this factor.
        contribution: ``normalized * weight * 100`` -- the points this factor
            added to the final score.
    """

    name: str
    description: str
    raw_value: float
    normalized: float
    weight: float
    contribution: float

    @classmethod
    def from_domain(cls, factor: RiskFactor) -> RiskFactorResponse:
        """Materialise the computed `contribution` property."""
        return cls(
            name=factor.name,
            description=factor.description,
            raw_value=factor.raw_value,
            normalized=factor.normalized,
            weight=factor.weight,
            contribution=factor.contribution,
        )


class RiskAssessmentResponse(BaseModel):
    """The risk engine's verdict on one proposed change set.

    Attributes:
        score: 0-100 composite risk score.
        level: Bucket derived from `score`.
        factors: Per-factor breakdown that sums to `score`.
        confidence: 0-1 confidence driven by metadata coverage.
        rationale: Human sentences explaining the dominant factors.
        deployment_confidence: 0-100 confidence that deploying is safe.
    """

    score: float
    level: RiskLevel
    factors: list[RiskFactorResponse] = Field(default_factory=list)
    confidence: float = 1.0
    rationale: list[str] = Field(default_factory=list)
    deployment_confidence: float = 0.0

    @classmethod
    def from_domain(cls, risk: RiskAssessment) -> RiskAssessmentResponse:
        """Materialise the computed `deployment_confidence` property."""
        return cls(
            score=risk.score,
            level=risk.level,
            factors=[RiskFactorResponse.from_domain(f) for f in risk.factors],
            confidence=risk.confidence,
            rationale=list(risk.rationale),
            deployment_confidence=risk.deployment_confidence,
        )


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #


class AnalyzeChangeRequest(BaseModel):
    """Body of ``POST /api/change-report/analyze``."""

    from_version: str = Field(min_length=1)
    to_version: str = Field(min_length=1)
    title: str | None = None
    author: str | None = None


class PlanGenerateRequest(BaseModel):
    """Body of ``POST /api/migration/generate`` and ``/api/rollback/generate``."""

    from_version: str = Field(min_length=1)
    to_version: str = Field(min_length=1)


# --------------------------------------------------------------------------- #
# Responses
# --------------------------------------------------------------------------- #


class ChangeSummary(BaseModel):
    """List-view row for a persisted change report.

    Produced by `ChangeReportRepository.list_summaries` and embedded in the
    dashboard payload.
    """

    report_id: str
    title: str = ""
    from_version: str = ""
    to_version: str = ""
    risk_score: float = 0.0
    risk_level: RiskLevel = RiskLevel.LOW
    breaking_changes: int = 0
    impacted_assets: int = 0
    status: str = "analyzed"
    created_at: datetime
    author: str | None = None

    @classmethod
    def from_report(cls, report: ChangeReport, *, status: str = "analyzed",
                    author: str | None = None) -> ChangeSummary:
        """Derive a summary directly from a full report.

        Used when the persistence layer is unavailable so list views still work.
        """
        return cls(
            report_id=report.report_id,
            title=report.title,
            from_version=report.from_version,
            to_version=report.to_version,
            risk_score=report.risk.score,
            risk_level=report.risk.level,
            breaking_changes=len(report.diff.breaking_changes),
            impacted_assets=len(report.impacted_assets),
            status=status,
            created_at=report.generated_at,
            author=author,
        )


class ChangeReportResponse(BaseModel):
    """The platform's headline artefact, serialised for the browser."""

    report_id: str
    title: str
    from_version: str
    to_version: str
    diff: SchemaDiffResponse
    impacted_assets: list[ImpactedAsset] = Field(default_factory=list)
    lineage: LineageGraph = Field(default_factory=LineageGraph)
    risk: RiskAssessmentResponse
    migration_plan: MigrationPlan | None = None
    rollback_plan: RollbackPlan | None = None
    explanation: AIExplanation | None = None
    gate: DeploymentGate | None = None
    agent_trace: list[AgentTraceEntry] = Field(default_factory=list)
    #: Which path the pipeline took: `deep` above the risk threshold, else
    #: `standard`. Sent so the report can show that a routing decision was
    #: made rather than leaving a reader to infer it from the trace.
    route: str = "standard"
    #: Investigator findings on the deep route: what the weighted score does
    #: not see. Narrative only -- no number here came from a model.
    investigation: str | None = None
    generated_at: datetime

    @classmethod
    def from_domain(cls, report: ChangeReport) -> ChangeReportResponse:
        """Convert a domain `ChangeReport` into its wire representation."""
        return cls(
            report_id=report.report_id,
            title=report.title,
            from_version=report.from_version,
            to_version=report.to_version,
            diff=SchemaDiffResponse.from_domain(report.diff),
            impacted_assets=list(report.impacted_assets),
            lineage=report.lineage,
            risk=RiskAssessmentResponse.from_domain(report.risk),
            migration_plan=report.migration_plan,
            rollback_plan=report.rollback_plan,
            explanation=report.explanation,
            gate=report.gate,
            agent_trace=list(report.agent_trace),
            route=report.route,
            investigation=report.investigation,
            generated_at=report.generated_at,
        )
