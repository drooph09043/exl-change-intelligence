"""Framework-agnostic domain model.

This module is the heart of the platform's contract: engines, agents, adapters
and the API layer all speak in terms of these objects. It deliberately depends
on nothing but the standard library and Pydantic so that it can be imported from
any layer without creating a cycle.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import (
    AssetType,
    BreakingSeverity,
    ChangeType,
    Criticality,
    DeploymentDecision,
    RiskLevel,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DomainModel(BaseModel):
    """Base class enabling attribute population from ORM objects."""

    model_config = ConfigDict(from_attributes=True, use_enum_values=False)


# --------------------------------------------------------------------------- #
# Schema description
# --------------------------------------------------------------------------- #


class ColumnDefinition(DomainModel):
    """A single column within a table schema version."""

    name: str
    data_type: str
    nullable: bool = True
    primary_key: bool = False
    unique: bool = False
    default: str | None = None
    foreign_key: str | None = Field(
        default=None, description="Target in `table.column` form, if any."
    )
    description: str | None = None
    pii: bool = False
    tags: list[str] = Field(default_factory=list)

    @property
    def qualified_name(self) -> str:
        return self.name.lower()


class TableSchema(DomainModel):
    """Structural definition of one table at a point in time."""

    name: str
    columns: list[ColumnDefinition] = Field(default_factory=list)
    description: str | None = None
    owner: str | None = None
    domain: str | None = None
    criticality: Criticality = Criticality.TIER_2

    def column(self, name: str) -> ColumnDefinition | None:
        lowered = name.lower()
        return next((c for c in self.columns if c.name.lower() == lowered), None)

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


#: Suffix marking a schema version as an in-progress draft. Drafts are
#: proposals: they live in the catalog so they can be diffed and analysed, but
#: they are never "what is live in production" and never the latest published
#: version. `Catalog.baseline_version` and `Catalog.latest_version` both filter
#: them out -- without that, a draft whose name sorts before `v1` would silently
#: become the baseline the whole lineage graph is built from.
DRAFT_SUFFIX = "-draft"


def is_draft(version: str) -> bool:
    """Whether a version name refers to an editable draft rather than a
    published version."""
    return version.endswith(DRAFT_SUFFIX)


class SchemaVersion(DomainModel):
    """A named, immutable snapshot of a whole database schema."""

    version: str
    tables: list[TableSchema] = Field(default_factory=list)
    description: str | None = None
    created_at: datetime = Field(default_factory=_utcnow)
    parent_version: str | None = Field(
        default=None,
        description=(
            "Version this one was branched from. Set on drafts, absent on the "
            "shipped published versions. It is the only comparison that isolates "
            "what the editor actually changed: diffing a draft of `v2` against "
            "`v1` reports `v2`'s changes as well as the user's."
        ),
    )

    def table(self, name: str) -> TableSchema | None:
        lowered = name.lower()
        return next((t for t in self.tables if t.name.lower() == lowered), None)

    @property
    def table_names(self) -> list[str]:
        return [t.name for t in self.tables]


# --------------------------------------------------------------------------- #
# Schema diff
# --------------------------------------------------------------------------- #


class SchemaChange(DomainModel):
    """One atomic difference between two schema versions."""

    change_type: ChangeType
    severity: BreakingSeverity
    table: str
    column: str | None = None
    old_value: Any | None = None
    new_value: Any | None = None
    detail: str
    rename_confidence: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Set when the change was inferred as a rename rather than "
        "an independent add/drop pair.",
    )

    @property
    def target(self) -> str:
        """Fully-qualified asset key this change applies to."""
        return f"{self.table}.{self.column}" if self.column else self.table


class SchemaDiff(DomainModel):
    """Complete, ordered set of changes between two schema versions."""

    from_version: str
    to_version: str
    changes: list[SchemaChange] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=_utcnow)

    @property
    def breaking_changes(self) -> list[SchemaChange]:
        return [c for c in self.changes if c.severity is BreakingSeverity.BREAKING]

    @property
    def has_breaking_changes(self) -> bool:
        return bool(self.breaking_changes)

    @property
    def affected_tables(self) -> list[str]:
        return sorted({c.table for c in self.changes})

    def summary_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for change in self.changes:
            counts[change.change_type.value] = counts.get(change.change_type.value, 0) + 1
        return counts


# --------------------------------------------------------------------------- #
# Lineage
# --------------------------------------------------------------------------- #


class LineageNode(DomainModel):
    """A vertex in the enterprise lineage graph."""

    id: str
    name: str
    asset_type: AssetType
    criticality: Criticality = Criticality.TIER_2
    owner: str | None = None
    domain: str | None = None
    description: str | None = None
    columns: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class LineageEdge(DomainModel):
    """A directed dependency: `source` feeds `target`."""

    source: str
    target: str
    relationship: str = "FEEDS"
    columns: list[str] = Field(
        default_factory=list,
        description="Column-level provenance where known; empty means table-level.",
    )
    transformation: str | None = None


class LineageGraph(DomainModel):
    """A materialised subgraph returned to callers."""

    nodes: list[LineageNode] = Field(default_factory=list)
    edges: list[LineageEdge] = Field(default_factory=list)
    root_ids: list[str] = Field(default_factory=list)

    @property
    def node_ids(self) -> set[str]:
        return {n.id for n in self.nodes}


class ImpactedAsset(DomainModel):
    """A downstream asset reachable from a changed column or table."""

    node: LineageNode
    depth: int = Field(ge=0, description="Hops from the changed asset.")
    path: list[str] = Field(default_factory=list)
    triggering_changes: list[str] = Field(
        default_factory=list, description="Targets (`table.column`) that reach this asset."
    )
    impact_score: float = Field(default=0.0, ge=0.0, le=100.0)
    risk_level: RiskLevel = RiskLevel.LOW
    failure_mode: str | None = None


# --------------------------------------------------------------------------- #
# Risk
# --------------------------------------------------------------------------- #


class RiskFactor(DomainModel):
    """One weighted contribution to the overall risk score."""

    name: str
    description: str
    raw_value: float
    normalized: float = Field(ge=0.0, le=1.0)
    weight: float = Field(ge=0.0, le=1.0)

    @property
    def contribution(self) -> float:
        return round(self.normalized * self.weight * 100, 2)


class RiskAssessment(DomainModel):
    """Output of the risk engine for a single proposed change set."""

    score: float = Field(ge=0.0, le=100.0)
    level: RiskLevel
    factors: list[RiskFactor] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    rationale: list[str] = Field(default_factory=list)

    @property
    def deployment_confidence(self) -> float:
        """0-100 confidence that deploying this change is safe."""
        return round(max(0.0, 100.0 - self.score) * self.confidence, 1)


# --------------------------------------------------------------------------- #
# Migration & rollback
# --------------------------------------------------------------------------- #


class MigrationStep(DomainModel):
    """One ordered, individually reversible unit of a migration plan."""

    order: int
    title: str
    description: str
    sql: str | None = None
    phase: str = Field(
        default="expand",
        description="expand | migrate | contract, per the expand/contract pattern.",
    )
    estimated_duration_minutes: int = 5
    reversible: bool = True
    validation: str | None = None


class OwnerNotification(DomainModel):
    """A notification the migration plan says must be sent."""

    owner: str
    channel: str
    assets: list[str] = Field(default_factory=list)
    message: str


class MigrationPlan(DomainModel):
    """A complete, zero-downtime migration strategy."""

    strategy: str
    summary: str
    steps: list[MigrationStep] = Field(default_factory=list)
    notifications: list[OwnerNotification] = Field(default_factory=list)
    validation_checklist: list[str] = Field(default_factory=list)
    estimated_duration_minutes: int = 0
    deprecation_window_days: int = 30
    requires_downtime: bool = False


class RollbackStep(DomainModel):
    order: int
    title: str
    description: str
    sql: str | None = None
    verification: str | None = None


class RollbackPlan(DomainModel):
    """How to safely undo the migration, and when to trigger it."""

    strategy: str
    summary: str
    steps: list[RollbackStep] = Field(default_factory=list)
    triggers: list[str] = Field(default_factory=list)
    data_loss_risk: RiskLevel = RiskLevel.LOW
    estimated_duration_minutes: int = 0
    point_of_no_return: str | None = None


# --------------------------------------------------------------------------- #
# Aggregate report
# --------------------------------------------------------------------------- #


class AIExplanation(DomainModel):
    """Natural-language narrative produced by the explanation agent."""

    headline: str
    plain_english: str
    why_risky: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    business_impact: str | None = None
    generated_by: str = "explanation_agent"
    model: str | None = None


class DeploymentGate(DomainModel):
    """The go / no-go decision plus the reasoning behind it."""

    decision: DeploymentDecision
    confidence: float = Field(ge=0.0, le=100.0)
    blocking_reasons: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    required_approvers: list[str] = Field(default_factory=list)


class ChangeReport(DomainModel):
    """The platform's headline artefact: everything about one proposed change."""

    report_id: str
    title: str
    from_version: str
    to_version: str
    diff: SchemaDiff
    impacted_assets: list[ImpactedAsset] = Field(default_factory=list)
    lineage: LineageGraph = Field(default_factory=LineageGraph)
    risk: RiskAssessment
    migration_plan: MigrationPlan | None = None
    rollback_plan: RollbackPlan | None = None
    explanation: AIExplanation | None = None
    gate: DeploymentGate | None = None
    agent_trace: list["AgentTraceEntry"] = Field(default_factory=list)
    #: Which route the pipeline took: `deep` when the change scored above the
    #: configured threshold and earned an investigation and a critique,
    #: `standard` otherwise. Recorded so a reader can see that a decision was
    #: made and which way it went, rather than inferring it from the trace.
    route: str = "standard"
    #: Findings from the investigator -- what the weighted score does not see.
    #: Narrative only; it never moved a number.
    investigation: str | None = None
    generated_at: datetime = Field(default_factory=_utcnow)

    def assets_by_type(self, asset_type: AssetType) -> list[ImpactedAsset]:
        return [a for a in self.impacted_assets if a.node.asset_type is asset_type]


class AgentTraceEntry(DomainModel):
    """Observability record for one agent execution in the LangGraph run."""

    agent: str
    status: str = "completed"
    started_at: datetime = Field(default_factory=_utcnow)
    duration_ms: int = 0
    summary: str = ""
    tokens_used: int | None = None
    error: str | None = None


ChangeReport.model_rebuild()
