"""Change-report routes (CONTRACTS.md §2.5): the platform's headline flow.

`POST /analyze` is the one route that drives the whole LangGraph pipeline
end-to-end and persists the result; the two `GET` routes just read it back.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request, status

from app.api.deps import (
    DependencyUnavailableError,
    get_client_ip,
    get_current_user,
    get_db,
    get_pipeline_dep,
)
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.schemas.auth import User
from app.schemas.report import AnalyzeChangeRequest, ChangeReportResponse, ChangeSummary

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

    from app.agents.orchestrator import ChangeAnalysisPipeline

logger = get_logger(__name__)

router = APIRouter(prefix="/change-report", tags=["change-report"])


def _record_audit(actor: str, *, action: str, resource_id: str, ip_address: str | None) -> None:
    """Write a best-effort audit entry. Auditing must never fail the request."""
    try:
        from app.services.audit_service import AuditService

        AuditService().record(
            actor=actor,
            action=action,
            resource_type="change_report",
            resource_id=resource_id,
            ip_address=ip_address,
        )
    except Exception as exc:  # noqa: BLE001 - audit is best effort
        logger.debug("change_report_audit_skipped", extra={"error": str(exc)})


@router.post(
    "/analyze",
    response_model=ChangeReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Run the full change-analysis pipeline and persist the report",
)
def analyze(
    payload: AnalyzeChangeRequest,
    request: Request,
    pipeline: "ChangeAnalysisPipeline" = Depends(get_pipeline_dep),
    session: "Session" = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ChangeReportResponse:
    """Diff two schema versions and run every downstream agent.

    Args:
        payload: The version pair to compare, plus an optional title/author.
        request: Used to attribute the run to a client IP for the audit trail.
        pipeline: The wired `ChangeAnalysisPipeline` -- schema, lineage, impact,
            migration, rollback and explanation, in order.
        session: Database session the resulting report is persisted through.
        user: The authenticated caller, credited as the author when the request
            does not name one explicitly.

    Returns:
        The full, persisted `ChangeReport`.

    Raises:
        NotFoundError: When either version is absent from the catalog.
    """
    author = payload.author or user.username
    report = pipeline.run(
        payload.from_version,
        payload.to_version,
        title=payload.title,
        author=author,
    )

    try:
        from app.db.repositories import ChangeReportRepository

        ChangeReportRepository(session).save(report, author=author, status="analyzed")
    except ImportError as exc:
        logger.warning("change_report_persistence_unavailable", extra={"error": str(exc)})

    _record_audit(
        author,
        action="change_report.analyze",
        resource_id=report.report_id,
        ip_address=get_client_ip(request),
    )
    return ChangeReportResponse.from_domain(report)


@router.get(
    "",
    response_model=list[ChangeSummary],
    summary="List recently analysed change reports",
)
def list_reports(session: "Session" = Depends(get_db)) -> list[ChangeSummary]:
    """Return recent reports, newest first.

    Raises:
        DependencyUnavailableError: When the persistence layer has not landed.
    """
    try:
        from app.db.repositories import ChangeReportRepository
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The persistence layer is not available.",
            detail={"module": "app.db.repositories"},
        ) from exc
    rows = ChangeReportRepository(session).list_summaries()
    return [ChangeSummary.model_validate(row) for row in rows]


@router.get(
    "/{report_id}",
    response_model=ChangeReportResponse,
    summary="Fetch one full change report",
)
def get_report(report_id: str, session: "Session" = Depends(get_db)) -> ChangeReportResponse:
    """Return a persisted report by id.

    Raises:
        NotFoundError: When the report id is unknown.
        DependencyUnavailableError: When the persistence layer has not landed.
    """
    try:
        from app.db.repositories import ChangeReportRepository
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The persistence layer is not available.",
            detail={"module": "app.db.repositories"},
        ) from exc
    report = ChangeReportRepository(session).get(report_id)
    if report is None:
        raise NotFoundError(
            f"Change report '{report_id}' was not found.", detail={"report_id": report_id}
        )
    return ChangeReportResponse.from_domain(report)
