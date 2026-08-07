"""Persisted change reports.

The denormalised columns exist purely so the dashboard and list endpoints can
filter and aggregate without deserialising every payload; `payload` remains the
single source of truth and rehydrates into a full `ChangeReport`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Float, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base, JSONColumn, to_iso, utcnow
from app.domain.enums import RiskLevel

__all__ = ["ChangeReportRecord"]


class ChangeReportRecord(Base):
    """One analysed change, stored whole plus its query-friendly projections."""

    __tablename__ = "change_reports"
    __table_args__ = (
        Index("ix_change_reports_created_at", "created_at"),
        Index("ix_change_reports_risk_level", "risk_level"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    from_version: Mapped[str] = mapped_column(String(32), nullable=False)
    to_version: Mapped[str] = mapped_column(String(32), nullable=False)
    risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    risk_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default=RiskLevel.LOW.value
    )
    breaking_changes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    impacted_assets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="analyzed")
    author: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONColumn, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    def to_summary(self) -> dict[str, Any]:
        """Return the `ChangeSummary` wire shape from CONTRACTS.md §2.2."""
        return {
            "report_id": self.id,
            "title": self.title,
            "from_version": self.from_version,
            "to_version": self.to_version,
            "risk_score": self.risk_score,
            "risk_level": self.risk_level,
            "breaking_changes": self.breaking_changes,
            "impacted_assets": self.impacted_assets,
            "status": self.status,
            "created_at": to_iso(self.created_at),
            "author": self.author,
        }
