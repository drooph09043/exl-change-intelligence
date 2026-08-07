"""Outbound notification simulator (CONTRACTS.md §2.10, BUILD_SPEC.md §5).

Nothing in this demo actually calls Slack or Microsoft Teams. Instead, each
channel gets a renderer that produces the *exact* JSON payload a real
integration would POST to its incoming webhook -- Slack's Block Kit shape for
``slack``, a classic MessageCard for ``teams``, and a plain-text envelope for
``email``. That rendered payload is what gets persisted as `body`, so the
notifications page in the UI shows an operator something that looks and reads
like the real thing, not a placeholder string.

`render_notification_payload` is exposed at module scope (rather than kept
private) so `app.db.seed.demo_seed` can build realistic, backdated historical
notifications through the same renderer without going through `send`'s
session lifecycle.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable, ContextManager

from app.core.logging import get_logger
from app.db.repositories import NotificationRepository
from app.db.session import session_scope, to_iso, utcnow
from app.domain.enums import NotificationChannel
from app.domain.models import ChangeReport

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

__all__ = ["NotificationService", "render_notification_payload"]

_BRAND = "EXL Change Intelligence Platform"


def _channel_value(channel: NotificationChannel | str) -> str:
    """Normalise a channel argument to its plain string value."""
    return str(getattr(channel, "value", channel)).lower()


def render_notification_payload(
    channel: NotificationChannel | str, *, recipient: str, subject: str, body: str
) -> str:
    """Render the exact wire payload a real integration would send.

    Args:
        channel: One of `NotificationChannel` (or its string value).
        recipient: Slack channel/user, Teams webhook target, or email address.
        subject: Short headline, used as the Slack header / Teams title /
            email subject line.
        body: The message content.

    Returns:
        A pretty-printed JSON document for ``slack``/``teams``, or a
        plain-text envelope for ``email``/anything else.
    """
    channel_value = _channel_value(channel)
    sent_at = to_iso(utcnow())

    if channel_value == NotificationChannel.SLACK.value:
        payload = {
            "channel": recipient,
            "text": subject,
            "blocks": [
                {
                    "type": "header",
                    "text": {"type": "plain_text", "text": subject[:150], "emoji": True},
                },
                {"type": "section", "text": {"type": "mrkdwn", "text": body}},
                {"type": "divider"},
                {
                    "type": "context",
                    "elements": [
                        {"type": "mrkdwn", "text": f"Sent by *{_BRAND}* at {sent_at}"}
                    ],
                },
            ],
        }
        return json.dumps(payload, indent=2)

    if channel_value == NotificationChannel.TEAMS.value:
        payload = {
            "@type": "MessageCard",
            "@context": "http://schema.org/extensions",
            "themeColor": "0B3D91",
            "summary": subject,
            "title": subject,
            "text": body,
            "sections": [
                {
                    "activityTitle": _BRAND,
                    "activitySubtitle": sent_at,
                    "text": body,
                    "markdown": True,
                }
            ],
            "potentialAction": [
                {
                    "@type": "OpenUri",
                    "name": "Open in EXL Change Intelligence",
                    "targets": [{"os": "default", "uri": "https://exl-cip.local/change-report"}],
                }
            ],
        }
        return json.dumps(payload, indent=2)

    # Email (or any future channel): a readable plain-text envelope.
    return (
        f"To: {recipient}\n"
        f"From: notifications@exl-cip.local\n"
        f"Subject: {subject}\n"
        f"Date: {sent_at}\n"
        f"\n"
        f"{body}\n"
        f"\n"
        f"-- {_BRAND}"
    )


class NotificationService:
    """Render and "deliver" Slack / Teams / email notifications."""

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

    def send(
        self,
        *,
        channel: NotificationChannel | str,
        recipient: str,
        subject: str,
        body: str,
        report_id: str | None = None,
    ) -> dict[str, Any]:
        """Render a channel-shaped payload and persist it as "sent".

        Args:
            channel: Delivery channel.
            recipient: Slack channel/user, Teams target, or email address.
            subject: Short headline.
            body: The plain-language message being delivered.
            report_id: The change report this notification concerns, if any.

        Returns:
            The persisted `NotificationRecord` in wire shape (§2.10), with
            `body` holding the fully rendered channel payload.
        """
        rendered = render_notification_payload(
            channel, recipient=recipient, subject=subject, body=body
        )
        with self._session_factory() as session:
            record = NotificationRepository(session).create(
                channel=_channel_value(channel),
                recipient=recipient,
                subject=subject,
                body=rendered,
                status="sent",
                report_id=report_id,
            )
        logger.info(
            "notification_sent",
            extra={"channel": _channel_value(channel), "recipient": recipient, "report_id": report_id},
        )
        return record

    def notify_owners(self, report: ChangeReport) -> list[dict[str, Any]]:
        """Send one notification per owner notification on a report's migration plan.

        Args:
            report: A fully analysed change report. Owners and their messages
                come from `report.migration_plan.notifications`; nothing is
                sent when there is no migration plan.

        Returns:
            The persisted notification records, in the order they were sent.
        """
        if report.migration_plan is None or not report.migration_plan.notifications:
            return []

        subject = (
            f"Action required: {report.from_version} -> {report.to_version} schema change "
            f"({report.title})"[:512]
        )
        results: list[dict[str, Any]] = []
        for notification in report.migration_plan.notifications:
            results.append(
                self.send(
                    channel=notification.channel,
                    recipient=notification.owner,
                    subject=subject,
                    body=notification.message,
                    report_id=report.report_id,
                )
            )
        return results

    def list(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Return notifications newest-first.

        Args:
            limit: Maximum number of rows to return.
        """
        with self._session_factory() as session:
            return NotificationRepository(session).list(limit=limit)
