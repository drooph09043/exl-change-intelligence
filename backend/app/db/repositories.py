"""Repositories: the only place SQL is written against the ORM models.

Every method returns either a domain model (`ChangeReport`) or a plain,
JSON-ready `dict` in the wire shape declared in `docs/CONTRACTS.md`. Nothing
leaks a detached ORM instance, so callers can close the session immediately and
still serialise the result.

Repositories never commit implicitly *except* where the operation is the whole
unit of work (`save`, `record`, `create`); those flush and commit so that
service code stays free of transaction bookkeeping.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.db.models import (
    AuditLogRecord,
    ChangeReportRecord,
    ChatMessageRecord,
    ChatSessionRecord,
    DeploymentRecord,
    NotificationRecord,
    User,
)
from app.db.session import ensure_utc, to_iso, utcnow
from app.domain.enums import DeploymentDecision, DeploymentStatus, NotificationChannel, RiskLevel
from app.domain.models import ChangeReport

logger = get_logger(__name__)

__all__ = [
    "AuditRepository",
    "ChangeReportRepository",
    "ChatRepository",
    "DeploymentRepository",
    "NotificationRepository",
    "UserRepository",
    "new_id",
]

#: Statuses that mean a change is no longer awaiting a human decision.
_CLOSED_REPORT_STATUSES: frozenset[str] = frozenset(
    {
        DeploymentStatus.DEPLOYED.value,
        DeploymentStatus.REJECTED.value,
        DeploymentStatus.ROLLED_BACK.value,
        "closed",
        "cancelled",
    }
)

_FAILED_DEPLOYMENT_STATUSES: frozenset[str] = frozenset(
    {DeploymentStatus.FAILED.value, DeploymentStatus.ROLLED_BACK.value}
)


def new_id(prefix: str, *, length: int = 8) -> str:
    """Return a short, prefixed identifier, e.g. ``dep_1a2b3c4d``."""
    return f"{prefix}_{uuid.uuid4().hex[:length]}"


def _cutoff(days: int) -> datetime:
    """Return the UTC timestamp `days` days ago."""
    return utcnow() - timedelta(days=days)


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #


class UserRepository:
    """Read/write access to platform user accounts."""

    def __init__(self, session: Session) -> None:
        """Bind the repository to an open session."""
        self.session = session

    def get(self, user_id: str) -> User | None:
        """Return the user with this id, or None."""
        return self.session.get(User, user_id)

    def get_by_username(self, username: str) -> User | None:
        """Return the user with this username (case-insensitive), or None."""
        stmt = select(User).where(func.lower(User.username) == username.strip().lower())
        return self.session.execute(stmt).scalar_one_or_none()

    def list(self) -> list[dict[str, Any]]:
        """Return every user, ordered by username, without password hashes."""
        stmt = select(User).order_by(User.username)
        return [u.to_dict() for u in self.session.execute(stmt).scalars()]

    def count(self) -> int:
        """Return the total number of user rows."""
        return int(self.session.execute(select(func.count()).select_from(User)).scalar_one())

    def create(
        self,
        *,
        username: str,
        email: str,
        full_name: str,
        hashed_password: str,
        role: str,
        avatar_color: str = "#6366f1",
        user_id: str | None = None,
        is_active: bool = True,
    ) -> User:
        """Insert a user and commit.

        Returns:
            The persisted `User`.
        """
        user = User(
            id=user_id or new_id("usr"),
            username=username,
            email=email,
            full_name=full_name,
            hashed_password=hashed_password,
            role=role,
            avatar_color=avatar_color,
            is_active=is_active,
            created_at=utcnow(),
        )
        self.session.add(user)
        self.session.commit()
        return user


# --------------------------------------------------------------------------- #
# Change reports
# --------------------------------------------------------------------------- #


class ChangeReportRepository:
    """Persistence for the platform's headline artefact."""

    def __init__(self, session: Session) -> None:
        """Bind the repository to an open session."""
        self.session = session

    def save(self, report: ChangeReport, *, author: str, status: str = "analyzed") -> None:
        """Insert or update a change report.

        The whole report is serialised into `payload` with
        `model_dump(mode="json")`; the scalar columns are projections used for
        listing, filtering and dashboard aggregation.

        Args:
            report: The fully analysed report.
            author: Username credited with the change.
            status: Lifecycle status, e.g. ``analyzed``/``approved``/``deployed``.
        """
        payload = report.model_dump(mode="json")
        record = self.session.get(ChangeReportRecord, report.report_id)
        if record is None:
            record = ChangeReportRecord(id=report.report_id, created_at=report.generated_at)
            self.session.add(record)

        record.title = report.title
        record.from_version = report.from_version
        record.to_version = report.to_version
        record.risk_score = float(report.risk.score)
        record.risk_level = report.risk.level.value
        record.breaking_changes = len(report.diff.breaking_changes)
        record.impacted_assets = len(report.impacted_assets)
        record.status = status
        record.author = author
        record.payload = payload
        self.session.commit()
        logger.info(
            "change_report_saved",
            extra={"report_id": report.report_id, "risk": record.risk_score, "status": status},
        )

    def get(self, report_id: str) -> ChangeReport | None:
        """Rehydrate a stored report.

        Returns:
            The `ChangeReport`, or None when the id is unknown or the stored
            payload can no longer be validated against the current models.
        """
        record = self.session.get(ChangeReportRecord, report_id)
        if record is None:
            return None
        try:
            return ChangeReport.model_validate(record.payload)
        except Exception as exc:  # pragma: no cover - only on model drift
            logger.error(
                "change_report_payload_invalid",
                extra={"report_id": report_id, "error": str(exc)},
            )
            return None

    def list_summaries(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """Return recent reports in the `ChangeSummary` shape (newest first)."""
        stmt = (
            select(ChangeReportRecord)
            .order_by(ChangeReportRecord.created_at.desc(), ChangeReportRecord.id.desc())
            .limit(limit)
        )
        return [r.to_summary() for r in self.session.execute(stmt).scalars()]

    def count_since(self, days: int) -> int:
        """Return how many reports were created within the last `days` days."""
        stmt = (
            select(func.count())
            .select_from(ChangeReportRecord)
            .where(ChangeReportRecord.created_at >= _cutoff(days))
        )
        return int(self.session.execute(stmt).scalar_one())

    def risk_distribution(self) -> dict[str, int]:
        """Return report counts per risk level, always with all four keys."""
        distribution = {level.value: 0 for level in RiskLevel}
        stmt = select(ChangeReportRecord.risk_level, func.count()).group_by(
            ChangeReportRecord.risk_level
        )
        for level, count in self.session.execute(stmt):
            if level in distribution:
                distribution[level] = int(count)
        return distribution

    def count_open_high_risk(self) -> int:
        """Return open reports assessed as high or critical risk."""
        stmt = (
            select(func.count())
            .select_from(ChangeReportRecord)
            .where(
                ChangeReportRecord.risk_level.in_(
                    [RiskLevel.HIGH.value, RiskLevel.CRITICAL.value]
                ),
                ChangeReportRecord.status.notin_(sorted(_CLOSED_REPORT_STATUSES)),
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def average_risk_score(self, *, days: int = 30) -> float | None:
        """Return the mean risk score over the window, or None when empty."""
        stmt = select(func.avg(ChangeReportRecord.risk_score)).where(
            ChangeReportRecord.created_at >= _cutoff(days)
        )
        value = self.session.execute(stmt).scalar_one_or_none()
        return None if value is None else float(value)

    def set_status(self, report_id: str, status: str) -> None:
        """Update a report's lifecycle status.

        Raises:
            NotFoundError: When the report does not exist.
        """
        record = self.session.get(ChangeReportRecord, report_id)
        if record is None:
            raise NotFoundError(f"Change report '{report_id}' was not found.")
        record.status = status
        self.session.commit()


# --------------------------------------------------------------------------- #
# Deployments
# --------------------------------------------------------------------------- #


class DeploymentRepository:
    """Persistence for deployment simulations and their approval decisions."""

    def __init__(self, session: Session) -> None:
        """Bind the repository to an open session."""
        self.session = session

    def create(
        self,
        *,
        report_id: str,
        decision: DeploymentDecision | str,
        status: DeploymentStatus | str,
        confidence: float,
        actor: str | None = None,
        comment: str | None = None,
        simulation_log: list[dict[str, Any]] | None = None,
        deployment_id: str | None = None,
        created_at: datetime | None = None,
        decided_at: datetime | None = None,
        decided_by: str | None = None,
    ) -> dict[str, Any]:
        """Insert a deployment row and commit.

        Returns:
            The persisted row in wire shape.
        """
        record = DeploymentRecord(
            id=deployment_id or new_id("dep"),
            report_id=report_id,
            decision=str(getattr(decision, "value", decision)),
            status=str(getattr(status, "value", status)),
            confidence=float(confidence),
            actor=actor,
            decided_by=decided_by,
            comment=comment,
            simulation_log=simulation_log or [],
            created_at=created_at or utcnow(),
            decided_at=decided_at,
        )
        self.session.add(record)
        self.session.commit()
        return record.to_dict()

    def get(self, deployment_id: str) -> dict[str, Any] | None:
        """Return one deployment in wire shape, or None."""
        record = self.session.get(DeploymentRecord, deployment_id)
        return None if record is None else record.to_dict()

    def _require(self, deployment_id: str) -> DeploymentRecord:
        record = self.session.get(DeploymentRecord, deployment_id)
        if record is None:
            raise NotFoundError(f"Deployment '{deployment_id}' was not found.")
        return record

    def decide(
        self,
        deployment_id: str,
        *,
        status: DeploymentStatus | str,
        actor: str,
        comment: str | None = None,
    ) -> dict[str, Any]:
        """Record a human decision on a pending deployment.

        Args:
            deployment_id: The deployment to update.
            status: The new lifecycle status.
            actor: Username of the approver/rejecter.
            comment: Free-text justification.

        Returns:
            The updated row in wire shape.

        Raises:
            NotFoundError: When the deployment does not exist.
        """
        record = self._require(deployment_id)
        record.status = str(getattr(status, "value", status))
        record.decided_by = actor
        record.decided_at = utcnow()
        if comment is not None:
            record.comment = comment
        self.session.commit()
        return record.to_dict()

    def approve(
        self, deployment_id: str, *, actor: str, comment: str | None = None
    ) -> dict[str, Any]:
        """Approve a deployment (see `decide`)."""
        return self.decide(
            deployment_id, status=DeploymentStatus.APPROVED, actor=actor, comment=comment
        )

    def reject(self, deployment_id: str, *, actor: str, reason: str) -> dict[str, Any]:
        """Reject a deployment, recording `reason` as the comment."""
        return self.decide(
            deployment_id, status=DeploymentStatus.REJECTED, actor=actor, comment=reason
        )

    def history(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Return deployments newest-first, in wire shape."""
        stmt = (
            select(DeploymentRecord)
            .order_by(DeploymentRecord.created_at.desc(), DeploymentRecord.id.desc())
            .limit(limit)
        )
        return [r.to_dict() for r in self.session.execute(stmt).scalars()]

    def for_report(self, report_id: str) -> list[dict[str, Any]]:
        """Return every deployment attached to one change report."""
        stmt = (
            select(DeploymentRecord)
            .where(DeploymentRecord.report_id == report_id)
            .order_by(DeploymentRecord.created_at.desc())
        )
        return [r.to_dict() for r in self.session.execute(stmt).scalars()]

    def count_by_status(self, *, days: int | None = 30) -> dict[str, int]:
        """Return deployment counts grouped by status.

        Args:
            days: Restrict to the last N days, or None for all history.
        """
        stmt = select(DeploymentRecord.status, func.count()).group_by(DeploymentRecord.status)
        if days is not None:
            stmt = stmt.where(DeploymentRecord.created_at >= _cutoff(days))
        return {str(status): int(count) for status, count in self.session.execute(stmt)}

    def outcome_counts(self, *, days: int = 30) -> tuple[int, int]:
        """Return `(successful, failed)` deployment counts for the window.

        Rolled-back deployments count as failures: the change reached production
        and had to be undone.
        """
        counts = self.count_by_status(days=days)
        successful = counts.get(DeploymentStatus.DEPLOYED.value, 0)
        failed = sum(counts.get(status, 0) for status in _FAILED_DEPLOYMENT_STATUSES)
        return successful, failed

    def daily_outcomes(self, *, days: int = 30) -> dict[str, dict[str, int]]:
        """Return `{date: {"success": n, "failed": m}}` over the window.

        Aggregation happens in Python so the same code works on SQLite and
        PostgreSQL without dialect-specific date functions.
        """
        stmt = select(DeploymentRecord.created_at, DeploymentRecord.status).where(
            DeploymentRecord.created_at >= _cutoff(days)
        )
        buckets: dict[str, dict[str, int]] = {}
        for created_at, status in self.session.execute(stmt):
            day = ensure_utc(created_at).date().isoformat()
            bucket = buckets.setdefault(day, {"success": 0, "failed": 0})
            if status == DeploymentStatus.DEPLOYED.value:
                bucket["success"] += 1
            elif status in _FAILED_DEPLOYMENT_STATUSES:
                bucket["failed"] += 1
        return buckets

    def count(self) -> int:
        """Return the total number of deployment rows."""
        stmt = select(func.count()).select_from(DeploymentRecord)
        return int(self.session.execute(stmt).scalar_one())


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #


class NotificationRepository:
    """Persistence for simulated outbound notifications."""

    def __init__(self, session: Session) -> None:
        """Bind the repository to an open session."""
        self.session = session

    def create(
        self,
        *,
        channel: NotificationChannel | str,
        recipient: str,
        subject: str,
        body: str,
        status: str = "sent",
        report_id: str | None = None,
        sent_at: datetime | None = None,
        notification_id: str | None = None,
    ) -> dict[str, Any]:
        """Insert a notification row and commit.

        Returns:
            The persisted row in wire shape.
        """
        record = NotificationRecord(
            id=notification_id or new_id("ntf"),
            channel=str(getattr(channel, "value", channel)),
            recipient=recipient,
            subject=subject,
            body=body,
            status=status,
            report_id=report_id,
            sent_at=sent_at or utcnow(),
        )
        self.session.add(record)
        self.session.commit()
        return record.to_dict()

    def list(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Return notifications newest-first, in wire shape."""
        stmt = (
            select(NotificationRecord)
            .order_by(NotificationRecord.sent_at.desc(), NotificationRecord.id.desc())
            .limit(limit)
        )
        return [r.to_dict() for r in self.session.execute(stmt).scalars()]

    def for_report(self, report_id: str) -> list[dict[str, Any]]:
        """Return every notification raised for one change report."""
        stmt = (
            select(NotificationRecord)
            .where(NotificationRecord.report_id == report_id)
            .order_by(NotificationRecord.sent_at.desc())
        )
        return [r.to_dict() for r in self.session.execute(stmt).scalars()]

    def count(self) -> int:
        """Return the total number of notification rows."""
        stmt = select(func.count()).select_from(NotificationRecord)
        return int(self.session.execute(stmt).scalar_one())


# --------------------------------------------------------------------------- #
# Audit trail
# --------------------------------------------------------------------------- #


class AuditRepository:
    """Append-only persistence for the audit trail."""

    def __init__(self, session: Session) -> None:
        """Bind the repository to an open session."""
        self.session = session

    def record(
        self,
        *,
        actor: str,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        detail: str | None = None,
        ip_address: str | None = None,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Append one audit entry and commit.

        Returns:
            The persisted entry in wire shape.
        """
        record = AuditLogRecord(
            id=new_id("aud"),
            actor=actor,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail,
            ip_address=ip_address,
            created_at=created_at or utcnow(),
        )
        self.session.add(record)
        self.session.commit()
        return record.to_dict()

    def list(
        self,
        *,
        actor: str | None = None,
        action: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """Return a page of audit entries, newest first.

        Args:
            actor: Optional exact-match actor filter.
            action: Optional exact-match action filter.
            page: 1-based page number; values below 1 are clamped.
            page_size: Rows per page, clamped to 1..200.

        Returns:
            `{"items": [...], "total": int, "page": int, "page_size": int}`.
        """
        page = max(1, page)
        page_size = max(1, min(page_size, 200))

        filters = []
        if actor:
            filters.append(AuditLogRecord.actor == actor)
        if action:
            filters.append(AuditLogRecord.action == action)

        total_stmt = select(func.count()).select_from(AuditLogRecord)
        stmt = select(AuditLogRecord)
        if filters:
            total_stmt = total_stmt.where(*filters)
            stmt = stmt.where(*filters)

        total = int(self.session.execute(total_stmt).scalar_one())
        stmt = (
            stmt.order_by(AuditLogRecord.created_at.desc(), AuditLogRecord.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return {
            "items": [r.to_dict() for r in self.session.execute(stmt).scalars()],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    def count(self) -> int:
        """Return the total number of audit rows."""
        stmt = select(func.count()).select_from(AuditLogRecord)
        return int(self.session.execute(stmt).scalar_one())


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #


class ChatRepository:
    """Persistence for assistant conversations."""

    def __init__(self, session: Session) -> None:
        """Bind the repository to an open session."""
        self.session = session

    def create_session(
        self, *, user_id: str | None = None, title: str = "New conversation"
    ) -> str:
        """Create a conversation and commit.

        Returns:
            The new session id.
        """
        record = ChatSessionRecord(
            id=new_id("chat", length=12), user_id=user_id, title=title, created_at=utcnow()
        )
        self.session.add(record)
        self.session.commit()
        return record.id

    def ensure_session(
        self,
        session_id: str | None,
        *,
        user_id: str | None = None,
        title: str = "New conversation",
    ) -> str:
        """Return `session_id` if it exists, otherwise create a new session."""
        if session_id and self.session.get(ChatSessionRecord, session_id) is not None:
            return session_id
        return self.create_session(user_id=user_id, title=title)

    def add_message(
        self,
        session_id: str,
        *,
        role: str,
        content: str,
        citations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Append a message to a conversation and commit.

        Raises:
            NotFoundError: When the conversation does not exist.
        """
        if self.session.get(ChatSessionRecord, session_id) is None:
            raise NotFoundError(f"Chat session '{session_id}' was not found.")
        record = ChatMessageRecord(
            id=new_id("msg", length=12),
            session_id=session_id,
            role=role,
            content=content,
            citations=citations or [],
            created_at=utcnow(),
        )
        self.session.add(record)
        self.session.commit()
        return record.to_dict()

    def messages(self, session_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """Return a conversation's messages oldest-first.

        Raises:
            NotFoundError: When the conversation does not exist.
        """
        if self.session.get(ChatSessionRecord, session_id) is None:
            raise NotFoundError(f"Chat session '{session_id}' was not found.")
        stmt = (
            select(ChatMessageRecord)
            .where(ChatMessageRecord.session_id == session_id)
            .order_by(ChatMessageRecord.created_at, ChatMessageRecord.id)
            .limit(limit)
        )
        return [m.to_dict() for m in self.session.execute(stmt).scalars()]

    def get_session(self, session_id: str) -> dict[str, Any]:
        """Return `{"session_id", "messages": [...]}` per CONTRACTS.md §2.9.

        Raises:
            NotFoundError: When the conversation does not exist.
        """
        return {"session_id": session_id, "messages": self.messages(session_id)}

    def list_sessions(
        self, *, user_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return conversation metadata, newest first."""
        stmt = select(ChatSessionRecord).order_by(ChatSessionRecord.created_at.desc())
        if user_id:
            stmt = stmt.where(ChatSessionRecord.user_id == user_id)
        return [s.to_dict() for s in self.session.execute(stmt.limit(limit)).scalars()]
