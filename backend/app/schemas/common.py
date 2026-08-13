"""Cross-cutting DTOs: the error envelope, pagination, health, audit, webhooks.

Everything declared here mirrors `frontend/src/types/api.ts` field for field.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import NotificationChannel, RiskLevel

T = TypeVar("T")


# --------------------------------------------------------------------------- #
# Error envelope (CONTRACTS.md §2 preamble)
# --------------------------------------------------------------------------- #


class ErrorBody(BaseModel):
    """The inner object of the standard error envelope."""

    code: str = Field(description="Stable, machine-readable error code.")
    message: str = Field(description="Human-readable summary safe to display.")
    detail: Any | None = Field(
        default=None, description="Optional structured context; never internals."
    )


class ErrorEnvelope(BaseModel):
    """Every non-2xx response body produced by this API."""

    error: ErrorBody


# --------------------------------------------------------------------------- #
# Pagination
# --------------------------------------------------------------------------- #


class Page(BaseModel, Generic[T]):
    """A single page of results.

    Attributes:
        items: The rows for the requested page.
        total: Total number of rows matching the query across all pages.
        page: 1-based index of the returned page.
        page_size: Maximum number of rows per page.
    """

    items: list[T] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50


# --------------------------------------------------------------------------- #
# Health
# --------------------------------------------------------------------------- #


class ComponentHealth(BaseModel):
    """Health of one subsystem. Extra provider-specific keys are preserved."""

    model_config = ConfigDict(extra="allow")

    healthy: bool = False
    detail: str | None = None


class HealthResponse(BaseModel):
    """Payload of the unauthenticated ``GET /health`` probe.

    `cache` is informational only and never affects `status`: every
    cache-backed read degrades to "compute it every time" when the cache is
    unavailable, so a down cache is never a readiness problem.
    """

    status: str = Field(description="``ok`` when every load-bearing component is healthy.")
    app: dict[str, Any]
    database: ComponentHealth
    graph: ComponentHealth
    llm: ComponentHealth
    cache: ComponentHealth = Field(default_factory=ComponentHealth)
    checked_at: datetime


# --------------------------------------------------------------------------- #
# Notifications (CONTRACTS.md §2.10)
# --------------------------------------------------------------------------- #


class NotificationRecord(BaseModel):
    """A simulated Slack/Teams/email notification that the platform sent."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    channel: NotificationChannel
    recipient: str
    subject: str
    body: str
    status: str = "sent"
    sent_at: datetime | None = None
    report_id: str | None = None


class SendNotificationRequest(BaseModel):
    """Body of ``POST /api/notifications/send``."""

    channel: NotificationChannel
    recipient: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)
    report_id: str | None = None


# --------------------------------------------------------------------------- #
# Audit (CONTRACTS.md §2.10)
# --------------------------------------------------------------------------- #


class AuditEntry(BaseModel):
    """One immutable record of who did what, when."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    actor: str
    action: str
    resource_type: str
    resource_id: str | None = None
    detail: str | None = None
    ip_address: str | None = None
    created_at: datetime


# --------------------------------------------------------------------------- #
# Webhooks (CONTRACTS.md §2.11)
# --------------------------------------------------------------------------- #


class WebhookRepository(BaseModel):
    """The ``repository`` object of a GitHub push payload."""

    model_config = ConfigDict(extra="ignore")

    full_name: str = "unknown/unknown"


class WebhookPusher(BaseModel):
    """The ``pusher`` object of a GitHub push payload."""

    model_config = ConfigDict(extra="ignore")

    name: str = "unknown"


class WebhookCommit(BaseModel):
    """The ``head_commit`` object of a GitHub push payload."""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    message: str = ""


class WebhookSchemaChange(BaseModel):
    """The platform-specific ``schema_change`` block of the push payload."""

    model_config = ConfigDict(extra="ignore")

    from_version: str
    to_version: str


class GithubWebhookPayload(BaseModel):
    """The subset of a GitHub push payload the simulator consumes."""

    model_config = ConfigDict(extra="ignore")

    repository: WebhookRepository = Field(default_factory=WebhookRepository)
    pusher: WebhookPusher = Field(default_factory=WebhookPusher)
    head_commit: WebhookCommit = Field(default_factory=WebhookCommit)
    schema_change: WebhookSchemaChange


class GithubWebhookResponse(BaseModel):
    """What the CI system receives back once analysis completes."""

    report_id: str
    status: str
    risk_level: RiskLevel
