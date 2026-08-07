"""GitHub webhook simulator (CONTRACTS.md §2.11).

The one route in the API surface that is neither `/api/auth/login` nor
`/health`/`/api/docs` yet still runs unauthenticated -- a real CI push event
carries no bearer token, so `app.api.v1` mounts this router without the global
auth dependency.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request, status

from app.api.deps import DependencyUnavailableError, get_client_ip, get_db, get_graph_store_dep
from app.core.logging import get_logger
from app.schemas.common import GithubWebhookPayload, GithubWebhookResponse

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post(
    "/github",
    response_model=GithubWebhookResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Simulate a GitHub push that changes the schema, triggering full analysis",
)
def github_push(
    payload: GithubWebhookPayload,
    request: Request,
    session: "Session" = Depends(get_db),
) -> GithubWebhookResponse:
    """Run the change-analysis pipeline for the version pair in the push event.

    Args:
        payload: The subset of a GitHub push payload the simulator consumes.
        request: Used to attribute the run to a client IP for the audit trail.
        session: Database session the resulting report is persisted through.

    Returns:
        `{report_id, status, risk_level}` per CONTRACTS.md §2.11.

    Raises:
        NotFoundError: When either version named in the payload is unknown.
        DependencyUnavailableError: When the analysis pipeline has not landed.
    """
    try:
        from app.agents.orchestrator import build_pipeline
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The change-analysis pipeline is not available.",
            detail={"module": "app.agents.orchestrator"},
        ) from exc

    get_graph_store_dep()  # ensure the graph is loaded before traversal

    actor = payload.pusher.name or "github-webhook"
    commit_message = payload.head_commit.message or "Schema change"
    title = f"{payload.repository.full_name}: {commit_message}"[:512]

    report = build_pipeline().run(
        payload.schema_change.from_version,
        payload.schema_change.to_version,
        title=title,
        author=actor,
    )

    try:
        from app.db.repositories import ChangeReportRepository

        ChangeReportRepository(session).save(report, author=actor, status="analyzed")
    except ImportError as exc:
        logger.warning("webhook_persistence_unavailable", extra={"error": str(exc)})

    try:
        from app.services.audit_service import AuditService

        AuditService().record(
            actor=actor,
            action="webhook.github_push",
            resource_type="change_report",
            resource_id=report.report_id,
            detail=f"{payload.repository.full_name}@{payload.head_commit.id or 'unknown'}",
            ip_address=get_client_ip(request),
        )
    except Exception as exc:  # noqa: BLE001 - audit is best effort
        logger.debug("webhook_audit_skipped", extra={"error": str(exc)})

    return GithubWebhookResponse(
        report_id=report.report_id,
        status="analyzed",
        risk_level=report.risk.level,
    )
