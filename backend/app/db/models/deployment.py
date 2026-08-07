"""Deployment gate decisions and their simulation transcripts."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Float, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base, JSONColumn, to_iso, utcnow
from app.domain.enums import DeploymentDecision, DeploymentStatus

__all__ = ["DeploymentRecord"]


class DeploymentRecord(Base):
    """One deployment attempt for a change report.

    `actor` is whoever requested the deployment; `decided_by` is whoever later
    approved or rejected it, which is what the API surfaces as `approved_by`.
    """

    __tablename__ = "deployments"
    __table_args__ = (
        Index("ix_deployments_created_at", "created_at"),
        Index("ix_deployments_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    report_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    decision: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DeploymentDecision.REQUIRES_APPROVAL.value
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DeploymentStatus.PENDING.value
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    actor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    comment: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    simulation_log: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONColumn, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)

    def to_dict(self) -> dict[str, Any]:
        """Return the `DeploymentRecord` wire shape used by the frontend."""
        return {
            "id": self.id,
            "report_id": self.report_id,
            "decision": self.decision,
            "status": self.status,
            "confidence": self.confidence,
            "requested_by": self.actor,
            "approved_by": self.decided_by,
            "comment": self.comment,
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.decided_at),
            "simulation_log": list(self.simulation_log or []),
        }
