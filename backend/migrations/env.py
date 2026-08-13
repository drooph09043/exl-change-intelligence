"""Alembic environment: wired to `app.db.session.Base.metadata` and
`get_settings().database_url`, so migrations always target the exact same
database the running application uses -- no separate `sqlalchemy.url` in
`alembic.ini` to keep in sync.
"""

from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# Import the app package (backend/ is on sys.path via alembic.ini's
# `prepend_sys_path = .`) and register every ORM mapper on Base.metadata --
# the same import `app.db.session.init_db()` relies on.
import app.db.models  # noqa: F401 - side effect: registers mappers
from app.core.config import get_settings
from app.db.session import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Always defer to the application's own settings rather than a static URL in
# alembic.ini, so `DATABASE_URL` (or `.env`) is the single source of truth in
# every environment (local SQLite, CI, docker compose Postgres).
config.set_main_option("sqlalchemy.url", get_settings().database_url)


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a live DB connection (`--sql` mode)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
