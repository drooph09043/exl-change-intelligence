"""Executive dashboard DTOs (CONTRACTS.md §2.2).

Every field carries a default so that a partially-populated payload from
`DashboardService.summary()` degrades to zeros rather than a 500.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.report import ChangeSummary

__all__ = [
    "DashboardSummary",
    "DashboardTrends",
    "DeploymentTrendPoint",
    "TrendPoint",
]


class TrendPoint(BaseModel):
    """A single dated value on a trend line."""

    date: str
    value: float = 0.0


class DeploymentTrendPoint(BaseModel):
    """A single day's deployment outcomes."""

    date: str
    success: int = 0
    failed: int = 0


class DashboardTrends(BaseModel):
    """The five 30-day series rendered on the dashboard."""

    trust_score: list[TrendPoint] = Field(default_factory=list)
    risk: list[TrendPoint] = Field(default_factory=list)
    deployments: list[DeploymentTrendPoint] = Field(default_factory=list)
    revenue: list[TrendPoint] = Field(default_factory=list)
    orders: list[TrendPoint] = Field(default_factory=list)


class DashboardSummary(BaseModel):
    """Response of ``GET /api/dashboard/summary``.

    Attributes:
        trust_score: 0-100 composite health of the estate.
        deployment_confidence: 0-100 confidence in the current change queue.
        assets_monitored: Total lineage nodes under management.
        assets_by_type: Node counts keyed by `AssetType` value.
        changes_last_30_days: Reports analysed in the trailing 30 days.
        failed_deployments: Failed deployments in the same window.
        successful_deployments: Successful deployments in the same window.
        open_high_risk_changes: Reports at high/critical risk awaiting a decision.
        risk_distribution: Report counts keyed by `RiskLevel` value.
        recent_changes: Most recent change reports, newest first.
        trends: 30 daily points per series.
    """

    trust_score: float = 0.0
    deployment_confidence: float = 0.0
    assets_monitored: int = 0
    assets_by_type: dict[str, int] = Field(default_factory=dict)
    changes_last_30_days: int = 0
    failed_deployments: int = 0
    successful_deployments: int = 0
    open_high_risk_changes: int = 0
    risk_distribution: dict[str, int] = Field(default_factory=dict)
    recent_changes: list[ChangeSummary] = Field(default_factory=list)
    trends: DashboardTrends = Field(default_factory=DashboardTrends)
