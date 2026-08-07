"""Conversational sessions with the change-intelligence assistant."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base, JSONColumn, to_iso, utcnow

__all__ = ["ChatMessageRecord", "ChatSessionRecord"]


class ChatSessionRecord(Base):
    """A named conversation thread belonging to one user."""

    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="New conversation")
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    messages: Mapped[list["ChatMessageRecord"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ChatMessageRecord.created_at",
    )

    def to_dict(self) -> dict[str, Any]:
        """Return session metadata without its messages."""
        return {
            "session_id": self.id,
            "user_id": self.user_id,
            "title": self.title,
            "created_at": to_iso(self.created_at),
        }


class ChatMessageRecord(Base):
    """One turn in a chat session, with the citations that grounded it."""

    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_session_created", "session_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONColumn, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    session: Mapped[ChatSessionRecord] = relationship(back_populates="messages")

    def to_dict(self) -> dict[str, Any]:
        """Return the `ChatMessage` wire shape from CONTRACTS.md §2.9."""
        return {
            "id": self.id,
            "role": self.role,
            "content": self.content,
            "citations": list(self.citations or []),
            "created_at": to_iso(self.created_at),
        }
