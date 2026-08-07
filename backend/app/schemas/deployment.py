"""Deployment simulation and approval DTOs (CONTRACTS.md §2.8)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import DeploymentDecision, DeploymentStatus

__all__ = [
    "DeploymentApproveRequest",
    "DeploymentRecord",
    "DeploymentRejectRequest",
    "DeploymentSimulation",
    "SimulateRequest",
    "SimulationLogEntry",
]


class SimulateRequest(BaseModel):
    """Body of ``POST /api/deployment/simulate``."""

    report_id: str = Field(min_length=1)


class SimulationLogEntry(BaseModel):
    """One line of the dry-run console output."""

    model_config = ConfigDict(extra="ignore")

    step: str
    status: str
    message: str = ""
    timestamp: datetime


class DeploymentSimulation(BaseModel):
    """Result of a dry run against the deployment gate.

    Attributes:
        decision: The gate's verdict.
        confidence: 0-100 confidence in the verdict.
        blocking_reasons: Why a rejection or approval requirement was raised.
        conditions: Conditions attached to a conditional approval.
        required_approvers: Owners whose sign-off is needed.
        simulation_log: Ordered dry-run steps with their outcomes.
        deployment_id: Identifier of the persisted deployment record, when the
            persistence layer is available.
    """

    model_config = ConfigDict(extra="ignore")

    decision: DeploymentDecision
    confidence: float = 0.0
    blocking_reasons: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    required_approvers: list[str] = Field(default_factory=list)
    simulation_log: list[SimulationLogEntry] = Field(default_factory=list)
    deployment_id: str | None = None


class DeploymentRecord(BaseModel):
    """A persisted deployment decision and its approval state."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: str
    report_id: str = ""
    decision: DeploymentDecision = DeploymentDecision.REQUIRES_APPROVAL
    status: DeploymentStatus = DeploymentStatus.PENDING
    confidence: float = 0.0
    requested_by: str | None = None
    approved_by: str | None = None
    comment: str | None = None
    created_at: datetime
    updated_at: datetime | None = None


class DeploymentApproveRequest(BaseModel):
    """Body of ``POST /api/deployment/{deployment_id}/approve``."""

    comment: str | None = None


class DeploymentRejectRequest(BaseModel):
    """Body of ``POST /api/deployment/{deployment_id}/reject``."""

    reason: str = Field(min_length=1)
