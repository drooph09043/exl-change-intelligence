"""Audit-trail routes (CONTRACTS.md §2.10)."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import DependencyUnavailableError
from app.core.logging import get_logger
from app.schemas.common import AuditEntry, Page

logger = get_logger(__name__)

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=Page[AuditEntry], summary="Paginated audit trail")
def list_audit(
    actor: str | None = Query(default=None, description="Restrict to one actor"),
    action: str | None = Query(default=None, description="Restrict to one action"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> Page[AuditEntry]:
    """Return one page of audit entries, newest first.

    Raises:
        DependencyUnavailableError: When the audit service has not landed.
    """
    try:
        from app.services.audit_service import AuditService
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The audit service is not available.",
            detail={"module": "app.services.audit_service"},
        ) from exc

    result = AuditService().list(actor=actor, action=action, page=page, page_size=page_size)
    return Page[AuditEntry](
        items=[AuditEntry.model_validate(row) for row in result.get("items", [])],
        total=int(result.get("total", 0)),
        page=int(result.get("page", page)),
        page_size=int(result.get("page_size", page_size)),
    )
