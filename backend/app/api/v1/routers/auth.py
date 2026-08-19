"""Authentication routes (CONTRACTS.md §2.1).

``POST /api/auth/login`` is the only unauthenticated route in the API surface
besides ``/health`` and the webhook simulator.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request, status

from app.api.deps import (
    DependencyUnavailableError,
    get_client_ip,
    get_current_user,
    get_db,
    lookup_user_record,
    user_from_record,
)
from app.core.exceptions import AuthenticationError
from app.core.logging import get_logger
from app.schemas.auth import LoginRequest, LoginResponse, User

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _record_login_audit(actor: str, *, ip_address: str | None, success: bool) -> None:
    """Write a best-effort audit entry for a login attempt.

    Audit is observability, not correctness: a failure here must never turn a
    successful login into an error.
    """
    try:
        from app.services.audit_service import AuditService

        AuditService().record(
            actor=actor,
            action="auth.login" if success else "auth.login_failed",
            resource_type="user",
            resource_id=actor,
            ip_address=ip_address,
        )
    except Exception as exc:  # noqa: BLE001 - audit is best effort
        logger.debug("login_audit_skipped", extra={"error": str(exc)})


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    summary="Exchange username and password for a JWT",
)
def login(
    payload: LoginRequest,
    request: Request,
    session: "Session" = Depends(get_db),
) -> LoginResponse:
    """Authenticate a user and issue an access token.

    Args:
        payload: Username and password. Demo users are ``admin/admin123``,
            ``engineer/engineer123`` and ``analyst/analyst123``.
        request: Used to attribute the attempt to a client IP.
        session: Database session holding the user table.

    Returns:
        The signed token, its lifetime and the authenticated principal.

    Raises:
        AuthenticationError: When the credentials do not match an active user.
        DependencyUnavailableError: When the security layer has not landed.
    """
    try:
        from app.core.security import create_access_token, verify_password
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The security layer is not available.",
            detail={"module": "app.core.security"},
        ) from exc

    ip_address = get_client_ip(request)
    record: Any = lookup_user_record(session, payload.username)
    hashed = getattr(record, "hashed_password", None) if record is not None else None

    if record is None or not hashed or not verify_password(payload.password, hashed):
        _record_login_audit(payload.username, ip_address=ip_address, success=False)
        raise AuthenticationError("Incorrect username or password.")

    if getattr(record, "is_active", True) is False:
        raise AuthenticationError("This account has been deactivated.")

    user = user_from_record(record)
    token, expires_in = create_access_token(user.username, role=user.role.value)
    _record_login_audit(user.username, ip_address=ip_address, success=True)
    logger.info("login_succeeded", extra={"username": user.username, "role": user.role.value})

    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=user,
    )


@router.get(
    "/me",
    response_model=User,
    summary="Return the currently authenticated user",
)
def me(user: User = Depends(get_current_user)) -> User:
    """Return the principal the bearer token resolves to."""
    return user


@router.post(
    "/refresh",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    summary="Refresh an access token using a refresh token",
)
def refresh(
    payload: dict[str, str],
    session: "Session" = Depends(get_db),
) -> LoginResponse:
    """Obtain a new access token using a valid refresh token.

    This endpoint implements the OAuth2 token refresh flow, allowing clients to
    obtain a new short-lived access token without re-authenticating. The refresh
    token remains valid and can be used again.

    Args:
        payload: Must contain ``refresh_token`` field with a valid refresh token.
        session: Database session holding the user table.

    Returns:
        A new access token, its lifetime and the authenticated principal.

    Raises:
        AuthenticationError: When the refresh token is invalid, expired or missing.
    """
    try:
        from app.core.security import create_access_token, decode_refresh_token
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The security layer is not available.",
            detail={"module": "app.core.security"},
        ) from exc

    refresh_token = payload.get("refresh_token")
    if not refresh_token:
        raise AuthenticationError("No refresh token was supplied.")

    try:
        claims = decode_refresh_token(refresh_token)
    except AuthenticationError:
        raise

    username = claims.get("sub")
    record = lookup_user_record(session, username)
    if record is None or getattr(record, "is_active", True) is False:
        raise AuthenticationError("This account is no longer available.")

    user = user_from_record(record)
    token, expires_in = create_access_token(user.username, role=user.role.value)
    logger.info("token_refreshed", extra={"username": user.username})

    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=user,
    )
