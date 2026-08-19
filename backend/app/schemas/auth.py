"""Authentication DTOs (CONTRACTS.md §2.1).

Mirrors ``User``, ``LoginRequest`` and ``LoginResponse`` in
``frontend/src/types/api.ts`` field for field.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import UserRole

#: Fallback avatar colour when a user record predates the column.
DEFAULT_AVATAR_COLOR = "#0B3D91"


class User(BaseModel):
    """The authenticated principal, as returned to the browser.

    Attributes:
        id: Stable user identifier.
        username: Login handle, unique across the platform.
        email: Contact address, also used to match asset ownership.
        full_name: Display name.
        role: Authorisation role driving `require_role` checks.
        avatar_color: Hex colour the UI uses for the initials avatar.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    email: str = ""
    full_name: str = ""
    role: UserRole = UserRole.VIEWER
    avatar_color: str = DEFAULT_AVATAR_COLOR


class LoginRequest(BaseModel):
    """Body of ``POST /api/auth/login``."""

    username: str = Field(min_length=1, description="Demo users: admin, engineer, analyst.")
    password: str = Field(min_length=1)


class LoginResponse(BaseModel):
    """Successful login result.

    Attributes:
        access_token: Signed JWT to send as ``Authorization: Bearer <token>``.
        refresh_token: Long-lived token for obtaining new access tokens. Optional
            for backwards compatibility.
        token_type: Always ``bearer``.
        expires_in: Access token lifetime in seconds.
        user: The authenticated principal.
    """

    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int
    user: User
