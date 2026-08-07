"""Database engine, session factory and declarative base.

The platform is designed to run with **zero infrastructure**: the default
`settings.database_url` points at a SQLite file that is created on first use.
The exact same code path serves PostgreSQL in production -- only the URL
changes. Everything else in `app.db` builds on the three symbols exported here:
`engine`, `SessionLocal` and `Base`.

Tests (and any embedding process) can repoint the whole layer at a throwaway
database with `configure_engine()`; because `SessionLocal` is re-bound in place
rather than replaced, modules that already imported it keep working.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, DateTime, Engine, create_engine, event, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "Base",
    "JSONColumn",
    "SessionLocal",
    "TimestampColumn",
    "configure_engine",
    "current_engine",
    "db_health",
    "engine",
    "ensure_utc",
    "get_session",
    "init_db",
    "reset_engine",
    "session_scope",
    "to_iso",
    "utcnow",
]


# --------------------------------------------------------------------------- #
# Column types shared by every ORM model
# --------------------------------------------------------------------------- #

#: JSON payload column: native ``JSONB`` on PostgreSQL, serialised text on SQLite.
JSONColumn = JSON().with_variant(JSONB(), "postgresql")

#: Timezone-aware timestamp column. SQLite has no native tz, so values are
#: always stored in UTC and normalised back to aware datetimes on read.
TimestampColumn = DateTime(timezone=True)


def utcnow() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def ensure_utc(value: datetime) -> datetime:
    """Attach UTC to a naive datetime, or convert an aware one to UTC.

    SQLite has no timezone support, so timestamps round-trip as naive values;
    this restores the invariant that every datetime leaving the DB is aware.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def to_iso(value: datetime | None) -> str | None:
    """Render a datetime as an ISO-8601 UTC string, or `None`."""
    return None if value is None else ensure_utc(value).isoformat()


class Base(DeclarativeBase):
    """Declarative base for every ORM model in the platform.

    The `type_annotation_map` lets models annotate JSON payloads as plain
    `dict`/`list` and timestamps as `datetime` without repeating the column
    type on every attribute.
    """

    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy API
        dict[str, Any]: JSONColumn,
        list[dict[str, Any]]: JSONColumn,
        list[Any]: JSONColumn,
        datetime: TimestampColumn,
    }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        identifier = getattr(self, "id", None)
        return f"<{type(self).__name__} id={identifier!r}>"


# --------------------------------------------------------------------------- #
# Engine construction
# --------------------------------------------------------------------------- #


def _is_sqlite(url: str) -> bool:
    """Return True when `url` addresses a SQLite database."""
    return url.startswith("sqlite")


def sqlite_file_path(url: str) -> Path | None:
    """Extract the on-disk path from a SQLite URL.

    Args:
        url: A SQLAlchemy URL, e.g. ``sqlite:////var/data/app.db``.

    Returns:
        The filesystem path, or ``None`` for in-memory / non-SQLite URLs.
    """
    if not _is_sqlite(url):
        return None
    _, _, remainder = url.partition(":///")
    remainder = remainder.split("?", 1)[0].strip()
    if not remainder or remainder == ":memory:":
        return None
    return Path(remainder)


def _ensure_parent_dir(url: str) -> None:
    """Create the directory that will hold a SQLite file, if it is missing."""
    path = sqlite_file_path(url)
    if path is None:
        return
    parent = path.parent
    if parent and not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)
        logger.info("created_database_directory", extra={"path": str(parent)})


def _engine_kwargs(url: str, *, echo: bool) -> dict[str, Any]:
    """Build backend-appropriate `create_engine` keyword arguments."""
    kwargs: dict[str, Any] = {"echo": echo, "future": True, "pool_pre_ping": True}
    if _is_sqlite(url):
        # SQLite connections are bound to the creating thread by default, which
        # breaks FastAPI's threadpool; the check is safe because SQLAlchemy
        # serialises access through the pool.
        kwargs["connect_args"] = {"check_same_thread": False}
        if sqlite_file_path(url) is None:
            # ``:memory:`` databases vanish when their connection is returned to
            # the pool, so every session must share one connection.
            kwargs["poolclass"] = StaticPool
    else:
        kwargs["pool_size"] = 10
        kwargs["max_overflow"] = 20
        kwargs["pool_recycle"] = 1800
    return kwargs


def create_db_engine(url: str, *, echo: bool = False) -> Engine:
    """Create an `Engine` for `url`, preparing the filesystem if needed.

    Args:
        url: SQLAlchemy database URL (SQLite or PostgreSQL).
        echo: When True, SQLAlchemy logs every statement.

    Returns:
        A configured, not-yet-connected `Engine`.
    """
    _ensure_parent_dir(url)
    new_engine = create_engine(url, **_engine_kwargs(url, echo=echo))
    if _is_sqlite(url):
        _register_sqlite_pragmas(new_engine)
    logger.info(
        "database_engine_created",
        extra={"dialect": new_engine.dialect.name, "url": _safe_url(url)},
    )
    return new_engine


def _safe_url(url: str) -> str:
    """Return `url` with any password redacted, safe for logs."""
    if "@" not in url or "://" not in url:
        return url
    scheme, _, rest = url.partition("://")
    credentials, _, host = rest.rpartition("@")
    if ":" in credentials:
        user, _, _password = credentials.partition(":")
        credentials = f"{user}:***"
    return f"{scheme}://{credentials}@{host}"


def _register_sqlite_pragmas(target: Engine) -> None:
    """Enable foreign-key enforcement on every new SQLite connection."""

    @event.listens_for(target, "connect")
    def _set_pragmas(dbapi_connection: Any, _record: Any) -> None:  # pragma: no cover
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


_settings = get_settings()

#: Process-wide engine. Rebind with `configure_engine()`.
engine: Engine = create_db_engine(_settings.database_url, echo=_settings.db_echo)

#: Process-wide session factory. Always re-bound in place, never replaced, so
#: `from app.db.session import SessionLocal` stays valid after reconfiguration.
SessionLocal: sessionmaker[Session] = sessionmaker(
    bind=engine,
    class_=Session,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def current_engine() -> Engine:
    """Return the engine currently bound to `SessionLocal`."""
    return engine


def configure_engine(database_url: str, *, echo: bool | None = None) -> Engine:
    """Point the whole persistence layer at a different database.

    Disposes the previous engine and re-binds `SessionLocal` in place. Used by
    tests to redirect writes to a temporary SQLite file.

    Args:
        database_url: The new SQLAlchemy URL.
        echo: Statement logging override; defaults to `settings.db_echo`.

    Returns:
        The newly created engine.
    """
    global engine
    previous = engine
    engine = create_db_engine(
        database_url, echo=get_settings().db_echo if echo is None else echo
    )
    SessionLocal.configure(bind=engine)
    if previous is not None:
        previous.dispose()
    return engine


def reset_engine() -> None:
    """Restore the engine configured by `settings.database_url`."""
    configure_engine(get_settings().database_url)


# --------------------------------------------------------------------------- #
# Session helpers
# --------------------------------------------------------------------------- #


def get_session() -> Iterator[Session]:
    """Yield a request-scoped session (FastAPI dependency).

    The session is rolled back on an unhandled exception and always closed.
    Committing is the caller's responsibility.

    Yields:
        An open SQLAlchemy `Session`.
    """
    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Provide a transactional scope around a series of operations.

    Commits on clean exit, rolls back on any exception, and always closes.

    Yields:
        An open SQLAlchemy `Session`.
    """
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    """Create every table declared on `Base`, if it does not already exist."""
    import app.db.models  # noqa: F401  - registers the mappers on Base.metadata

    Base.metadata.create_all(bind=engine)
    logger.info(
        "database_initialised",
        extra={"tables": len(Base.metadata.tables), "dialect": engine.dialect.name},
    )


def db_health() -> dict[str, Any]:
    """Return a health payload for `GET /health`.

    Returns:
        `{"status": "ok"|"error", "dialect": str, "url": str, "detail": str|None}`.
    """
    payload: dict[str, Any] = {
        "status": "ok",
        "dialect": engine.dialect.name,
        "url": _safe_url(str(engine.url)),
        "detail": None,
    }
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - defensive
        payload["status"] = "error"
        payload["detail"] = str(exc)
        logger.warning("database_health_check_failed", extra={"error": str(exc)})
    return payload
