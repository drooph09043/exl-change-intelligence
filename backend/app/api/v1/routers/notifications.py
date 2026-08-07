"""Notification simulator routes (CONTRACTS.md §2.10)."""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import DependencyUnavailableError
from app.core.logging import get_logger
from app.schemas.common import NotificationRecord, SendNotificationRequest

logger = get_logger(__name__)

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationRecord], summary="List sent notifications")
def list_notifications() -> list[NotificationRecord]:
    """Return notifications newest first.

    Raises:
        DependencyUnavailableError: When the notification service has not landed.
    """
    try:
        from app.services.notification_service import NotificationService
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The notification service is not available.",
            detail={"module": "app.services.notification_service"},
        ) from exc
    rows = NotificationService().list()
    return [NotificationRecord.model_validate(row) for row in rows]


@router.post(
    "/send",
    response_model=NotificationRecord,
    status_code=status.HTTP_201_CREATED,
    summary="Send (simulate) a Slack/Teams/email notification",
)
def send_notification(payload: SendNotificationRequest) -> NotificationRecord:
    """Render and "deliver" a notification through the configured simulator.

    Raises:
        DependencyUnavailableError: When the notification service has not landed.
    """
    try:
        from app.services.notification_service import NotificationService
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The notification service is not available.",
            detail={"module": "app.services.notification_service"},
        ) from exc
    result = NotificationService().send(
        channel=payload.channel,
        recipient=payload.recipient,
        subject=payload.subject,
        body=payload.body,
        report_id=payload.report_id,
    )
    return NotificationRecord.model_validate(result)
