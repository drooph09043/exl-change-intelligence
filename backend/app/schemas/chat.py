"""Conversational-analyst DTOs (CONTRACTS.md §2.9)."""

from __future__ import annotations

from typing import Any

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import AssetType
from app.domain.models import AgentTraceEntry

__all__ = [
    "ChatCitation",
    "ChatMessage",
    "ChatRequest",
    "ChatResponse",
    "ChatSession",
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ChatCitation(BaseModel):
    """A lineage asset the answer is grounded in."""

    model_config = ConfigDict(extra="ignore")

    asset_id: str
    name: str = ""
    asset_type: AssetType = AssetType.TABLE
    reason: str = ""


class ChatRequest(BaseModel):
    """Body of ``POST /api/chat``.

    Attributes:
        message: The analyst's question.
        session_id: Continue an existing conversation; omit to start one.
        report_id: Ground the answer in a specific change report.
    """

    message: str = Field(min_length=1)
    session_id: str | None = None
    report_id: str | None = None


class ChatResponse(BaseModel):
    """A grounded answer plus its provenance."""

    session_id: str
    message_id: str
    answer: str
    citations: list[ChatCitation] = Field(default_factory=list)
    suggested_questions: list[str] = Field(default_factory=list)
    agent_trace: list[AgentTraceEntry] = Field(default_factory=list)
    #: A column change the assistant calculated but did not perform. The client
    #: renders it for approval; nothing has been written.
    proposal: dict[str, Any] | None = None
    #: True when the deterministic analyser answered rather than a hosted
    #: model -- because none is configured, or because the configured one is
    #: unreachable. Shown in the UI so a degraded answer is never mistaken for
    #: model output.
    is_offline: bool = False
    created_at: datetime = Field(default_factory=_utcnow)


class ChatMessage(BaseModel):
    """One turn of a persisted conversation."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    role: Literal["user", "assistant", "system"] = "user"
    content: str = ""
    created_at: datetime = Field(default_factory=_utcnow)


class ChatSession(BaseModel):
    """Response of ``GET /api/chat/sessions/{session_id}``."""

    session_id: str
    messages: list[ChatMessage] = Field(default_factory=list)
