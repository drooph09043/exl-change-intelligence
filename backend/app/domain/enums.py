"""Canonical enumerations shared across every layer of the platform.

These values are part of the public API contract (they are serialised directly
into HTTP responses and persisted in the database), so members must only ever be
added -- never renamed or removed -- without a migration.
"""

from __future__ import annotations

from enum import Enum


class StrEnum(str, Enum):
    """String-valued enum that serialises to its value in JSON and SQL."""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return str(self.value)


class AssetType(StrEnum):
    """Every kind of node that can participate in the lineage graph."""

    TABLE = "table"
    COLUMN = "column"
    DASHBOARD = "dashboard"
    KPI = "kpi"
    ML_MODEL = "ml_model"
    API = "api"
    PIPELINE = "pipeline"
    REPORT = "report"
    DATA_CONTRACT = "data_contract"


class Criticality(StrEnum):
    """Business criticality tier declared on an asset by its owning team."""

    TIER_1 = "tier_1"  # revenue / regulatory impacting
    TIER_2 = "tier_2"  # important operational asset
    TIER_3 = "tier_3"  # internal / exploratory

    @property
    def weight(self) -> float:
        return {"tier_1": 1.0, "tier_2": 0.6, "tier_3": 0.3}[self.value]


class RiskLevel(StrEnum):
    """Human-facing bucket derived from the numeric risk score."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @classmethod
    def from_score(cls, score: float) -> "RiskLevel":
        if score >= 80:
            return cls.CRITICAL
        if score >= 60:
            return cls.HIGH
        if score >= 30:
            return cls.MEDIUM
        return cls.LOW


class ChangeType(StrEnum):
    """Categories of schema change the diff engine can emit."""

    TABLE_ADDED = "table_added"
    TABLE_REMOVED = "table_removed"
    TABLE_RENAMED = "table_renamed"
    COLUMN_ADDED = "column_added"
    COLUMN_REMOVED = "column_removed"
    COLUMN_RENAMED = "column_renamed"
    TYPE_CHANGED = "type_changed"
    NULLABILITY_CHANGED = "nullability_changed"
    PRIMARY_KEY_CHANGED = "primary_key_changed"
    FOREIGN_KEY_CHANGED = "foreign_key_changed"
    DEFAULT_CHANGED = "default_changed"
    CONSTRAINT_CHANGED = "constraint_changed"


class BreakingSeverity(StrEnum):
    """Intrinsic severity of a change, independent of who consumes it."""

    BREAKING = "breaking"          # existing consumers will fail
    POTENTIALLY_BREAKING = "potentially_breaking"  # may fail depending on usage
    NON_BREAKING = "non_breaking"  # backwards compatible


class DeploymentDecision(StrEnum):
    """Verdict returned by the deployment gate."""

    APPROVED = "approved"
    APPROVED_WITH_CONDITIONS = "approved_with_conditions"
    REQUIRES_APPROVAL = "requires_approval"
    REJECTED = "rejected"


class DeploymentStatus(StrEnum):
    PENDING = "pending"
    ANALYZING = "analyzing"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    DEPLOYED = "deployed"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


class NotificationChannel(StrEnum):
    SLACK = "slack"
    TEAMS = "teams"
    EMAIL = "email"


class UserRole(StrEnum):
    ADMIN = "admin"
    DATA_ENGINEER = "data_engineer"
    ANALYST = "analyst"
    VIEWER = "viewer"


class AgentName(StrEnum):
    """Identifiers for the AI agents in the orchestration graph."""

    SCHEMA = "schema_agent"
    LINEAGE = "lineage_agent"
    IMPACT = "impact_agent"
    MIGRATION = "migration_agent"
    ROLLBACK = "rollback_agent"
    EXPLANATION = "explanation_agent"
    CHAT = "chat_agent"
    #: The two stages that make their own decisions. Named `agent` because
    #: unlike the deterministic stages above, they are.
    INVESTIGATOR = "investigator_agent"
    CRITIQUE = "critique_agent"
