"""Persistence layer: engine/session plumbing, ORM models and repositories.

Only rebind-safe symbols are re-exported here. The `engine` global can be
swapped at runtime by `configure_engine()`, so import it from
`app.db.session` (as a module attribute) rather than from this package.
"""

from __future__ import annotations

from app.db.session import (
    Base,
    SessionLocal,
    get_session,
    init_db,
    session_scope,
)

__all__ = [
    "Base",
    "SessionLocal",
    "get_session",
    "init_db",
    "session_scope",
]
