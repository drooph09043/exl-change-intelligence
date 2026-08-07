"""Deployment simulation and approval routes (CONTRACTS.md §2.8)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends

from app.api.deps import DependencyUnavailableError, get_current_user, get_db
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.schemas.auth import User
from app.schemas.deployment import (
    DeploymentApproveRequest,
    DeploymentRecord,
    DeploymentRejectRequest,
    DeploymentSimulation,
    SimulateRequest,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

router = APIRouter(prefix="/deployment", tags=["deployment"])


def _load_deployment_service() -> Any:  # noqa: ANN401 - lazily typed, see module docstring
    """Import the deployment service, translating a missing module to a 503."""
    try:
        from app.services.deployment_service import DeploymentService
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The deployment service is not available.",
            detail={"module": "app.services.deployment_service"},
        ) from exc
    return DeploymentService()


@router.post(
    "/simulate",
    response_model=DeploymentSimulation,
    summary="Dry-run the deployment gate against a persisted change report",
)
def simulate(payload: SimulateRequest, session: "Session" = Depends(get_db)) -> DeploymentSimulation:
    """Simulate deploying a previously analysed change.

    Raises:
        NotFoundError: When the report id is unknown.
        DependencyUnavailableError: When the deployment service has not landed.
    """
    try:
        from app.db.repositories import ChangeReportRepository
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The persistence layer is not available.",
            detail={"module": "app.db.repositories"},
        ) from exc

    report = ChangeReportRepository(session).get(payload.report_id)
    if report is None:
        raise NotFoundError(
            f"Change report '{payload.report_id}' was not found.",
            detail={"report_id": payload.report_id},
        )

    result = _load_deployment_service().simulate(report)
    return DeploymentSimulation.model_validate(result)


@router.post(
    "/{deployment_id}/approve",
    response_model=DeploymentRecord,
    summary="Approve a pending deployment",
)
def approve(
    deployment_id: str,
    payload: DeploymentApproveRequest,
    user: User = Depends(get_current_user),
) -> DeploymentRecord:
    """Record a human approval decision.

    Raises:
        NotFoundError: When the deployment id is unknown.
        DependencyUnavailableError: When the deployment service has not landed.
    """
    result = _load_deployment_service().approve(
        deployment_id, actor=user.username, comment=payload.comment
    )
    return DeploymentRecord.model_validate(result)


@router.post(
    "/{deployment_id}/reject",
    response_model=DeploymentRecord,
    summary="Reject a pending deployment",
)
def reject(
    deployment_id: str,
    payload: DeploymentRejectRequest,
    user: User = Depends(get_current_user),
) -> DeploymentRecord:
    """Record a human rejection decision.

    Raises:
        NotFoundError: When the deployment id is unknown.
        DependencyUnavailableError: When the deployment service has not landed.
    """
    result = _load_deployment_service().reject(
        deployment_id, actor=user.username, reason=payload.reason
    )
    return DeploymentRecord.model_validate(result)


@router.get(
    "",
    response_model=list[DeploymentRecord],
    summary="List deployment history, newest first",
)
def history() -> list[DeploymentRecord]:
    """Return every deployment decision recorded so far.

    Raises:
        DependencyUnavailableError: When the deployment service has not landed.
    """
    rows = _load_deployment_service().history()
    return [DeploymentRecord.model_validate(row) for row in rows]
