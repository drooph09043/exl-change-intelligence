"""Outbound owner notifications (Slack / Teams / email simulators)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base, to_iso, utcnow
from app.domain.enums import NotificationChannel

__all__ = ["NotificationRecord"]


class NotificationRecord(Base):
    """A single rendered, "delivered" notification.

    `body` holds the channel-shaped payload exactly as it would have been posted
    to the webhook (Slack Block Kit JSON, Teams MessageCard JSON, or plain text
    for email), so the UI can show operators what the integration really sends.
    """

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_sent_at", "sent_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel: Mapped[str] = mapped_column(
        String(16), nullable=False, default=NotificationChannel.SLACK.value
    )
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="sent")
    report_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(nullable=True, default=utcnow)

    def to_dict(self) -> dict[str, Any]:
        """Return the wire shape from CONTRACTS.md §2.10."""
        return {
            "id": self.id,
            "channel": self.channel,
            "recipient": self.recipient,
            "subject": self.subject,
            "body": self.body,
            "status": self.status,
            "sent_at": to_iso(self.sent_at),
            "report_id": self.report_id,
        }
