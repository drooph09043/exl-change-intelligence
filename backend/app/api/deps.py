"""FastAPI dependency providers shared by every router.

This module is the single integration seam between the HTTP layer and the rest
of the platform. Two rules keep it robust while streams land independently:

1. **Frozen modules are imported at module scope.** Catalog, graph store, LLM
   provider and the lineage service are complete, so importing them eagerly is
   safe and gives fast failure on a genuine breakage.
2. **Everything owned by another stream is imported inside the provider.** A
   module that has not landed yet must degrade to a clean ``503`` on the routes
   that need it, never prevent the application from importing or starting.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.adapters.cache.base import CacheStore
from app.adapters.cache.factory import get_cache_store
from app.adapters.graph.base import GraphStore
from app.adapters.graph.factory import get_graph_store
from app.adapters.llm.base import LLMProvider
from app.adapters.llm.factory import get_llm_provider
from app.core.config import Settings, get_settings
from app.core.exceptions import AppError, AuthenticationError, AuthorizationError
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.enums import UserRole
from app.services.catalog import get_catalog
from app.services.lineage_service import LineageService
from app.schemas.auth import DEFAULT_AVATAR_COLOR, User

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

#: ``auto_error=False`` so a missing header produces our own 401 envelope rather
#: than Starlette's ``{"detail": ...}`` shape.
bearer_scheme = HTTPBearer(auto_error=False, description="JWT issued by /api/auth/login")

#: Set once the in-memory graph has been checked for content this process.
_graph_checked = False


class DependencyUnavailableError(AppError):
    """A subsystem this route needs is not installed or not configured.

    Raised instead of letting an ``ImportError`` escape as a 500, so the client
    receives the standard envelope and the log names the missing module.
    """

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "dependency_unavailable"
    message = "A required platform component is unavailable."


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #


def get_settings_dep() -> Settings:
    """Return the process-wide settings singleton."""
    return get_settings()


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #


def get_db() -> Iterator["Session"]:
    """Yield a database session for the lifetime of one request.

    Yields:
        An open SQLAlchemy session, closed when the request completes.

    Raises:
        DependencyUnavailableError: When `app.db.session` has not landed.
    """
    try:
        from app.db.session import get_session
    except ImportError as exc:  # pragma: no cover - depends on build order
        logger.error("db_session_unavailable", extra={"error": str(exc)})
        raise DependencyUnavailableError(
            "The persistence layer is not available.",
            detail={"module": "app.db.session"},
        ) from exc
    yield from get_session()


@contextmanager
def optional_session() -> Iterator["Session | None"]:
    """Open a session if persistence is available, otherwise yield ``None``.

    Used by side-effecting-but-not-essential paths (audit trails, chat history)
    so that a missing or broken database degrades the feature rather than the
    request.
    """
    try:
        from app.db.session import session_scope
    except ImportError:
        yield None
        return
    try:
        with session_scope() as session:
            yield session
    except Exception as exc:  # noqa: BLE001 - best-effort persistence
        logger.warning("optional_session_failed", extra={"error": str(exc)})
        yield None


# --------------------------------------------------------------------------- #
# Catalog, graph and LLM
# --------------------------------------------------------------------------- #


def get_catalog_dep() -> Catalog:
    """Return the cached enterprise metadata catalog."""
    return get_catalog()


def get_graph_store_dep() -> GraphStore:
    """Return the lineage graph store, populating it on first use if empty.

    `app.services.bootstrap.bootstrap_platform` normally seeds the graph during
    lifespan startup. This fallback keeps every lineage and asset route working
    when bootstrap was skipped or failed, which is exactly when an operator most
    needs to inspect the graph.
    """
    global _graph_checked
    store = get_graph_store()
    if not _graph_checked:
        _graph_checked = True
        try:
            if int(store.health().get("nodes", 0) or 0) == 0:
                from app.services.graph_builder import populate_graph_store

                stats = populate_graph_store(store, get_catalog())
                logger.info("graph_populated_on_demand", extra=stats)
        except Exception as exc:  # noqa: BLE001 - never fail a read on this
            logger.warning("graph_population_failed", extra={"error": str(exc)})
    return store


def get_llm_provider_dep() -> LLMProvider:
    """Return the configured language-model provider."""
    return get_llm_provider()


def get_cache_store_dep() -> CacheStore:
    """Return the process-wide cache store (a no-op when Redis is absent)."""
    return get_cache_store()


def get_lineage_service(
    store: GraphStore = Depends(get_graph_store_dep),
    cache: CacheStore = Depends(get_cache_store_dep),
) -> LineageService:
    """Return the read-side lineage query service."""
    return LineageService(store, cache)


def get_impact_engine(
    store: GraphStore = Depends(get_graph_store_dep),
    catalog: Catalog = Depends(get_catalog_dep),
) -> Any:
    """Return an `ImpactEngine` bound to the current graph and catalog."""
    from app.engines.impact_engine import ImpactEngine

    return ImpactEngine(store, catalog)


def get_agent_context() -> Any:
    """Build the shared `AgentContext` handed to every agent.

    Raises:
        DependencyUnavailableError: When the agents stream has not landed.
    """
    try:
        from app.agents.base import AgentContext
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The AI agent layer is not available.",
            detail={"module": "app.agents.base"},
        ) from exc
    return AgentContext(
        catalog=get_catalog(),
        store=get_graph_store_dep(),
        llm=get_llm_provider(),
        settings=get_settings(),
        cache=get_cache_store(),
    )


def get_pipeline_dep() -> Any:
    """Return the wired change-analysis pipeline.

    Raises:
        DependencyUnavailableError: When the orchestrator has not landed.
    """
    try:
        from app.agents.orchestrator import build_pipeline
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The change-analysis pipeline is not available.",
            detail={"module": "app.agents.orchestrator"},
        ) from exc
    get_graph_store_dep()  # ensure the graph is loaded before traversal
    return build_pipeline()


# --------------------------------------------------------------------------- #
# Authentication and authorisation
# --------------------------------------------------------------------------- #


def _user_from_claims(claims: dict[str, Any]) -> User:
    """Build a `User` from JWT claims alone.

    The token is signed, so its claims are trustworthy. This path keeps the API
    usable for read-only work when the user table cannot be reached.
    """
    username = str(claims.get("sub") or claims.get("username") or "unknown")
    return User(
        id=str(claims.get("uid") or claims.get("sub") or username),
        username=username,
        email=str(claims.get("email") or f"{username}@retailx.com"),
        full_name=str(claims.get("full_name") or username.title()),
        role=_coerce_role(claims.get("role")),
        avatar_color=str(claims.get("avatar_color") or DEFAULT_AVATAR_COLOR),
    )


def _coerce_role(value: Any) -> UserRole:
    """Convert an arbitrary role value to a `UserRole`, defaulting to viewer."""
    try:
        return UserRole(str(value))
    except ValueError:
        return UserRole.VIEWER


def lookup_user_record(session: "Session | None", username: str) -> Any | None:
    """Load the raw user row, tolerating either persistence shape.

    The DB stream may expose a ``UserRepository`` or only the ORM model; both are
    supported so the API stream does not block on that decision. The raw record
    is returned (rather than a DTO) because the login route needs the password
    hash, which never leaves this layer.

    Args:
        session: An open session, or ``None`` when persistence is unavailable.
        username: The login handle to resolve.

    Returns:
        The ORM row, or ``None`` when absent or unreachable.
    """
    if session is None:
        return None
    try:
        try:
            from app.db.repositories import UserRepository  # type: ignore[attr-defined]

            return UserRepository(session).get_by_username(username)
        except (ImportError, AttributeError):
            from app.db.models.user import User as UserModel  # type: ignore[import-not-found]

            return session.query(UserModel).filter(UserModel.username == username).one_or_none()
    except Exception as exc:  # noqa: BLE001 - persistence is optional here
        logger.warning("user_lookup_failed", extra={"error": str(exc), "username": username})
        return None


def user_from_record(record: Any) -> User:
    """Project a user ORM row onto the public `User` DTO."""
    username = str(getattr(record, "username", "unknown"))
    return User(
        id=str(getattr(record, "id", username)),
        username=username,
        email=str(getattr(record, "email", "") or ""),
        full_name=str(getattr(record, "full_name", "") or ""),
        role=_coerce_role(getattr(record, "role", None)),
        avatar_color=str(getattr(record, "avatar_color", "") or DEFAULT_AVATAR_COLOR),
    )


def lookup_user(session: "Session | None", username: str) -> User | None:
    """Load a user by username and project it onto the public DTO."""
    record = lookup_user_record(session, username)
    return user_from_record(record) if record is not None else None


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> User:
    """Resolve the caller from the ``Authorization: Bearer`` header.

    The credential check runs before any optional import so that an
    unauthenticated request always returns ``401``, even when the persistence
    stream has not landed.

    Raises:
        AuthenticationError: When the header is missing, malformed or expired.
    """
    if credentials is None or not (credentials.credentials or "").strip():
        raise AuthenticationError("Authentication credentials were not provided.")
    if (credentials.scheme or "").lower() != "bearer":
        raise AuthenticationError("Unsupported authorization scheme.")

    try:
        from app.core.security import decode_access_token
    except ImportError as exc:
        raise DependencyUnavailableError(
            "The security layer is not available.",
            detail={"module": "app.core.security"},
        ) from exc

    claims = decode_access_token(credentials.credentials)
    username = str(claims.get("sub") or "")
    if not username:
        raise AuthenticationError("Token is missing its subject claim.")

    with optional_session() as session:
        user = lookup_user(session, username)
    return user or _user_from_claims(claims)


def require_role(*roles: UserRole) -> Callable[..., User]:
    """Build a dependency that admits only the listed roles.

    Args:
        *roles: Roles allowed through. An empty list admits any authenticated
            user, which makes the factory safe to use unconditionally.

    Returns:
        A FastAPI dependency yielding the current `User`.
    """
    allowed = {UserRole(r) for r in roles}

    def _dependency(user: User = Depends(get_current_user)) -> User:
        if allowed and user.role not in allowed:
            raise AuthorizationError(
                "Your role is not permitted to perform this action.",
                detail={"required": sorted(r.value for r in allowed), "actual": user.role.value},
            )
        return user

    return _dependency


def get_request_actor(user: User = Depends(get_current_user)) -> str:
    """Return the username to attribute audited actions to."""
    return user.username


def get_client_ip(request: Request) -> str | None:
    """Return the caller's IP, honouring a single ``X-Forwarded-For`` hop."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def get_request_id(request: Request) -> str:
    """Return the correlation id assigned by the request-id middleware."""
    return str(getattr(request.state, "request_id", ""))
