"""Platform user accounts and their roles."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base, to_iso, utcnow
from app.domain.enums import UserRole

__all__ = ["User"]


class User(Base):
    """An authenticated operator of the platform.

    Passwords are stored as opaque hashes produced by
    `app.core.security.hash_password`; the raw value never reaches the DB.
    """

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(
        String(32), nullable=False, default=UserRole.VIEWER.value
    )
    avatar_color: Mapped[str] = mapped_column(String(16), nullable=False, default="#6366f1")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    @property
    def user_role(self) -> UserRole:
        """Return `role` as a `UserRole`, defaulting to VIEWER when unknown."""
        try:
            return UserRole(self.role)
        except ValueError:  # pragma: no cover - defensive against stale rows
            return UserRole.VIEWER

    def to_public_dict(self) -> dict[str, Any]:
        """Return the `User` wire shape from CONTRACTS.md §2.1.

        Returns:
            `{id, username, email, full_name, role, avatar_color}` -- never the
            password hash.
        """
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "full_name": self.full_name,
            "role": self.role,
            "avatar_color": self.avatar_color,
        }

    def to_dict(self) -> dict[str, Any]:
        """Return the full non-secret row, including activity metadata."""
        return {
            **self.to_public_dict(),
            "is_active": self.is_active,
            "created_at": to_iso(self.created_at),
        }
