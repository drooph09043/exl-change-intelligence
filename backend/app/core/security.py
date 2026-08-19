"""Password hashing and JWT issuance/verification.

Two deliberate robustness decisions live here:

1. **Hashing never hard-fails.** `passlib[bcrypt]` is preferred, but a missing
   or ABI-broken bcrypt wheel is a common local-setup failure, so the module
   self-tests the backend at import and falls back to a stdlib PBKDF2-SHA256
   scheme. Both formats are verifiable, so a database seeded under one backend
   still authenticates under the other.
2. **Decoding raises one error type.** Every failure mode (expired, tampered,
   malformed, wrong algorithm) surfaces as `AuthenticationError`, which the API
   layer already renders as a 401.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Final

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError
from app.core.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "create_access_token",
    "create_refresh_token",
    "decode_access_token",
    "decode_refresh_token",
    "hash_password",
    "password_backend",
    "verify_password",
]


# --------------------------------------------------------------------------- #
# Password hashing
# --------------------------------------------------------------------------- #

_PBKDF2_PREFIX: Final[str] = "pbkdf2_sha256"
_PBKDF2_ITERATIONS: Final[int] = 260_000
_PBKDF2_SALT_BYTES: Final[int] = 16

_passlib_context: Any | None = None


def _load_passlib() -> Any | None:
    """Return a working passlib bcrypt context, or `None`.

    The context is exercised with a probe hash because an importable passlib
    can still fail at runtime when the compiled bcrypt backend is missing or
    mismatched.
    """
    try:
        from passlib.context import CryptContext  # noqa: PLC0415 - optional dependency

        context = CryptContext(schemes=["bcrypt"], deprecated="auto")
        probe = context.hash("exl-probe")
        if not context.verify("exl-probe", probe):  # pragma: no cover - defensive
            raise RuntimeError("passlib bcrypt round trip failed")
    except Exception as exc:  # pragma: no cover - depends on local wheels
        logger.warning(
            "passlib_bcrypt_unavailable_using_pbkdf2",
            extra={"error": f"{type(exc).__name__}: {exc}"},
        )
        return None
    return context


_passlib_context = _load_passlib()


def password_backend() -> str:
    """Return the active hashing backend name (`"bcrypt"` or `"pbkdf2_sha256"`)."""
    return "bcrypt" if _passlib_context is not None else _PBKDF2_PREFIX


def _pbkdf2_hash(raw: str, *, salt: bytes | None = None, iterations: int | None = None) -> str:
    """Hash `raw` with PBKDF2-SHA256 into a self-describing string.

    Args:
        raw: The plaintext password.
        salt: Explicit salt; a cryptographically random one is generated when
            omitted.
        iterations: PBKDF2 round count; defaults to `_PBKDF2_ITERATIONS`.

    Returns:
        `"pbkdf2_sha256$<iterations>$<b64 salt>$<b64 digest>"`.
    """
    salt = salt or secrets.token_bytes(_PBKDF2_SALT_BYTES)
    rounds = iterations or _PBKDF2_ITERATIONS
    digest = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), salt, rounds)
    encoded_salt = base64.b64encode(salt).decode("ascii")
    encoded_digest = base64.b64encode(digest).decode("ascii")
    return f"{_PBKDF2_PREFIX}${rounds}${encoded_salt}${encoded_digest}"


def _pbkdf2_verify(raw: str, hashed: str) -> bool:
    """Constant-time verification of a `_pbkdf2_hash` string."""
    try:
        prefix, rounds, encoded_salt, encoded_digest = hashed.split("$")
        if prefix != _PBKDF2_PREFIX:
            return False
        salt = base64.b64decode(encoded_salt)
        expected = base64.b64decode(encoded_digest)
    except (ValueError, TypeError, binascii.Error):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), salt, int(rounds))
    return hmac.compare_digest(candidate, expected)


def hash_password(raw: str) -> str:
    """Hash a plaintext password for storage.

    Args:
        raw: The plaintext password. Must be non-empty.

    Returns:
        An opaque, salted hash string. Two calls with the same input return
        different strings.

    Raises:
        ValueError: When `raw` is empty.
    """
    if not raw:
        raise ValueError("Password must not be empty.")
    if _passlib_context is not None:
        try:
            return str(_passlib_context.hash(raw))
        except Exception as exc:  # pragma: no cover - runtime backend failure
            logger.warning("bcrypt_hash_failed_falling_back", extra={"error": str(exc)})
    return _pbkdf2_hash(raw)


def verify_password(raw: str, hashed: str) -> bool:
    """Check a plaintext password against a stored hash.

    Accepts hashes produced by either backend, so credentials survive a change
    of hashing implementation.

    Args:
        raw: The candidate plaintext password.
        hashed: The stored hash.

    Returns:
        True when the password matches; False for any mismatch, malformed hash
        or backend error.
    """
    if not raw or not hashed:
        return False
    if hashed.startswith(f"{_PBKDF2_PREFIX}$"):
        return _pbkdf2_verify(raw, hashed)
    if _passlib_context is not None:
        try:
            return bool(_passlib_context.verify(raw, hashed))
        except Exception:  # malformed hash, unknown scheme, backend failure
            return False
    logger.warning("cannot_verify_hash_no_backend", extra={"scheme": hashed[:12]})
    return False


# --------------------------------------------------------------------------- #
# JWT access tokens
# --------------------------------------------------------------------------- #

try:  # pragma: no cover - exercised implicitly by whichever library is present
    from jose import JWTError, jwt as _jwt

    _JWT_ERRORS: tuple[type[Exception], ...] = (JWTError,)
except ImportError:  # pragma: no cover - fallback when python-jose is absent
    import jwt as _jwt  # type: ignore[no-redef]

    _JWT_ERRORS = (_jwt.PyJWTError,)  # type: ignore[attr-defined]


def create_access_token(
    subject: str, *, role: str, expires_minutes: int | None = None
) -> tuple[str, int]:
    """Mint a signed access token.

    Args:
        subject: The token subject -- the username of the authenticated user.
        role: The user's `UserRole` value, embedded so authorisation checks do
            not need a database round trip.
        expires_minutes: Lifetime override; defaults to
            `settings.access_token_expire_minutes`. Negative values are allowed
            so tests can mint already-expired tokens.

    Returns:
        A `(token, expires_in_seconds)` tuple, matching the `/api/auth/login`
        response contract.
    """
    settings = get_settings()
    minutes = (
        settings.access_token_expire_minutes if expires_minutes is None else expires_minutes
    )
    issued_at = datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(minutes=minutes)
    claims: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "type": "access",
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": uuid.uuid4().hex,
        "iss": settings.app_name,
    }
    token = _jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    # PyJWT < 2 returned bytes; normalise defensively.
    if isinstance(token, bytes):  # pragma: no cover - legacy PyJWT
        token = token.decode("utf-8")
    return token, int(minutes * 60)


def decode_access_token(token: str) -> dict[str, Any]:
    """Verify a token's signature and expiry and return its claims.

    Args:
        token: The raw JWT, without the `Bearer ` prefix.

    Returns:
        The decoded claim set, guaranteed to contain a non-empty `sub`.

    Raises:
        AuthenticationError: When the token is missing, malformed, expired,
            signed with the wrong key, or lacks a subject.
    """
    if not token:
        raise AuthenticationError("No access token was supplied.")
    settings = get_settings()
    try:
        claims: dict[str, Any] = _jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"verify_aud": False},
        )
    except _JWT_ERRORS as exc:
        raise AuthenticationError(
            "The access token is invalid or has expired.",
            detail=str(exc),
        ) from exc
    except Exception as exc:  # malformed input that never reached the verifier
        raise AuthenticationError(
            "The access token could not be decoded.", detail=str(exc)
        ) from exc

    if not claims.get("sub"):
        raise AuthenticationError("The access token has no subject claim.")
    return claims


# --------------------------------------------------------------------------- #
# JWT refresh tokens (production-ready token rotation)
# --------------------------------------------------------------------------- #


def create_refresh_token(
    subject: str, *, role: str, expires_days: int | None = None
) -> tuple[str, int]:
    """Mint a signed refresh token for long-lived authentication.

    Refresh tokens have a much longer lifetime (days) than access tokens (hours)
    and can be used to obtain a new access token without re-authenticating. This
    allows secure token rotation: short-lived access tokens minimize the window
    of compromise from leaked tokens, while refresh tokens allow seamless UX.

    Args:
        subject: The token subject -- the username of the authenticated user.
        role: The user's `UserRole` value.
        expires_days: Lifetime override; defaults to
            `settings.refresh_token_expire_days`. Negative values are allowed
            so tests can mint already-expired tokens.

    Returns:
        A `(token, expires_in_seconds)` tuple.
    """
    settings = get_settings()
    days = (
        settings.refresh_token_expire_days if expires_days is None else expires_days
    )
    issued_at = datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(days=days)
    claims: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "type": "refresh",
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": uuid.uuid4().hex,
        "iss": settings.app_name,
    }
    token = _jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    if isinstance(token, bytes):  # pragma: no cover - legacy PyJWT
        token = token.decode("utf-8")
    return token, int(days * 24 * 60 * 60)


def decode_refresh_token(token: str) -> dict[str, Any]:
    """Verify a refresh token's signature and expiry and return its claims.

    Args:
        token: The raw JWT, without the `Bearer ` prefix.

    Returns:
        The decoded claim set, guaranteed to contain a non-empty `sub` and
        `type: "refresh"`.

    Raises:
        AuthenticationError: When the token is invalid, expired, or not a
            refresh token.
    """
    if not token:
        raise AuthenticationError("No refresh token was supplied.")
    settings = get_settings()
    try:
        claims: dict[str, Any] = _jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"verify_aud": False},
        )
    except _JWT_ERRORS as exc:
        raise AuthenticationError(
            "The refresh token is invalid or has expired.",
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise AuthenticationError(
            "The refresh token could not be decoded.", detail=str(exc)
        ) from exc

    if not claims.get("sub"):
        raise AuthenticationError("The refresh token has no subject claim.")
    if claims.get("type") != "refresh":
        raise AuthenticationError("The token is not a refresh token.")
    return claims
