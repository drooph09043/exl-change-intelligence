"""Append-only audit trail service (CONTRACTS.md §2.10, BUILD_SPEC.md §5).

A thin, transaction-owning wrapper around `AuditRepository`. Every call opens
and closes its own session via `session_scope`, so callers (route handlers,
other services) never have to manage a transaction just to leave a paper
trail -- and, per the callers in `app/api/v1/routers/*`, auditing is always
best-effort: a failure here is logged by the caller and must never turn a
successful business operation into an error.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, ContextManager

from app.core.logging import get_logger
from app.db.repositories import AuditRepository
from app.db.session import session_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

__all__ = ["AuditService"]


class AuditService:
    """Record and query the platform's immutable audit log."""

    def __init__(
        self, session_factory: Callable[[], ContextManager["Session"]] | None = None
    ) -> None:
        """Initialise the service.

        Args:
            session_factory: A zero-argument callable returning a context
                manager that yields a `Session`, defaulting to
                `app.db.session.session_scope`. Overridable in tests.
        """
        self._session_factory = session_factory or session_scope

    def record(
        self,
        *,
        actor: str,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        detail: str | None = None,
        ip_address: str | None = None,
    ) -> None:
        """Append one audit entry.

        Args:
            actor: Username (or system identifier) responsible for the action.
            action: A dotted, machine-readable action name, e.g.
                ``"deployment.approve"``.
            resource_type: The kind of resource affected, e.g. ``"deployment"``.
            resource_id: The specific resource's id, when there is one.
            detail: Free-text context for a human reviewing the trail.
            ip_address: The caller's IP address, when known.
        """
        with self._session_factory() as session:
            AuditRepository(session).record(
                actor=actor,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                detail=detail,
                ip_address=ip_address,
            )
        logger.debug(
            "audit_entry_recorded",
            extra={"actor": actor, "action": action, "resource_type": resource_type},
        )

    def list(
        self,
        *,
        actor: str | None = None,
        action: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """Return one page of audit entries, newest first.

        Args:
            actor: Optional exact-match actor filter.
            action: Optional exact-match action filter.
            page: 1-based page number.
            page_size: Rows per page.

        Returns:
            `{"items": [...], "total": int, "page": int, "page_size": int}`.
        """
        with self._session_factory() as session:
            return AuditRepository(session).list(
                actor=actor, action=action, page=page, page_size=page_size
            )
