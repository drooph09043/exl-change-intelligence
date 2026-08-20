"""Conversational-analyst routes (CONTRACTS.md §2.9).

Persistence is best-effort: a conversation still works when the chat
repository has not landed, it just is not remembered across requests.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends

from app.api.deps import DependencyUnavailableError, get_agent_context, get_db
from app.core.logging import get_logger
from app.domain.models import ChangeReport
from app.schemas.chat import ChatRequest, ChatResponse, ChatSession

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


def _load_report(session: "Session", report_id: str | None) -> ChangeReport | None:
    """Best-effort lookup of the report to ground the answer in, if any."""
    if not report_id:
        return None
    try:
        from app.db.repositories import ChangeReportRepository

        return ChangeReportRepository(session).get(report_id)
    except ImportError:
        return None


class _ChatHistory:
    """Wraps chat persistence so the route works with or without it."""

    def __init__(self, session: "Session", session_id: str | None) -> None:
        self._repo: Any = None
        try:
            from app.db.repositories import ChatRepository

            self._repo = ChatRepository(session)
        except ImportError:
            self._repo = None
        self.session_id = self._ensure_session(session_id)

    def _ensure_session(self, session_id: str | None) -> str:
        if self._repo is not None:
            try:
                return self._repo.ensure_session(session_id)
            except Exception as exc:  # noqa: BLE001 - degrade to an ephemeral session
                logger.warning("chat_session_lookup_failed", extra={"error": str(exc)})
        return session_id or f"chat_{uuid.uuid4().hex[:12]}"

    def history(self) -> list[dict[str, str]]:
        if self._repo is None:
            return []
        try:
            return [
                {"role": m["role"], "content": m["content"]}
                for m in self._repo.messages(self.session_id)
            ]
        except Exception as exc:  # noqa: BLE001 - a fresh session has no history
            logger.debug("chat_history_unavailable", extra={"error": str(exc)})
            return []

    def append(self, role: str, content: str, *, citations: list[dict[str, Any]] | None = None) -> str:
        """Persist one turn, returning its message id (a fresh uuid if unavailable)."""
        if self._repo is not None:
            try:
                saved = self._repo.add_message(
                    self.session_id, role=role, content=content, citations=citations
                )
                return str(saved["id"])
            except Exception as exc:  # noqa: BLE001 - persistence is best effort
                logger.warning("chat_message_persist_failed", extra={"error": str(exc)})
        return f"msg_{uuid.uuid4().hex[:12]}"


@router.post("", response_model=ChatResponse, summary="Ask the change-intelligence assistant")
def chat(payload: ChatRequest, session: "Session" = Depends(get_db)) -> ChatResponse:
    """Answer a natural-language question, grounded in the lineage graph.

    Raises:
        DependencyUnavailableError: When the chat agent has not landed.
    """
    try:
        from app.agents.chat_agent import ChatAgent
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The chat agent is not available.", detail={"module": "app.agents.chat_agent"}
        ) from exc

    report = _load_report(session, payload.report_id)
    thread = _ChatHistory(session, payload.session_id)
    answer = ChatAgent(get_agent_context()).answer(
        payload.message, history=thread.history(), report=report
    )

    thread.append("user", payload.message)
    message_id = thread.append("assistant", answer.answer, citations=answer.citations)

    return ChatResponse(
        session_id=thread.session_id,
        message_id=message_id,
        answer=answer.answer,
        citations=answer.citations,
        suggested_questions=answer.suggested_questions,
        agent_trace=answer.trace,
        proposal=answer.proposal,
        is_offline=answer.is_offline,
    )


@router.get(
    "/sessions/{session_id}",
    response_model=ChatSession,
    summary="Fetch a conversation's transcript",
)
def get_session_messages(session_id: str, session: "Session" = Depends(get_db)) -> ChatSession:
    """Return every message in a conversation, oldest first.

    Raises:
        NotFoundError: When the conversation does not exist.
        DependencyUnavailableError: When the chat repository has not landed.
    """
    try:
        from app.db.repositories import ChatRepository
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The persistence layer is not available.",
            detail={"module": "app.db.repositories"},
        ) from exc
    data = ChatRepository(session).get_session(session_id)
    return ChatSession.model_validate(data)
