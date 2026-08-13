"""Ephemeral SQLite sandbox built from the shipped seed CSVs.

The Executable Proof Engine (`app.engines.verification_engine`) needs a real
database to run real, transpiled pipeline SQL against -- not a mock and not a
prediction. This module builds that database in memory from
`seed/data/*.csv`, whose columns are verified to match `metadata/schemas/*`
exactly, and tears it down when the caller is done. Nothing here is ever
persisted to disk.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from app.core.logging import get_logger
from app.domain.enums import ChangeType
from app.domain.models import SchemaChange, SchemaDiff, SchemaVersion, TableSchema

logger = get_logger(__name__)


def _sqlite_type(data_type: str) -> str:
    """Map a catalog column type to a SQLite storage class."""
    upper = data_type.upper()
    if "INT" in upper:
        return "INTEGER"
    if any(token in upper for token in ("DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "REAL")):
        return "REAL"
    return "TEXT"


def _create_table(conn: sqlite3.Connection, table: TableSchema) -> None:
    columns = []
    for column in table.columns:
        definition = f'"{column.name}" {_sqlite_type(column.data_type)}'
        if column.primary_key:
            definition += " PRIMARY KEY"
        columns.append(definition)
    conn.execute(f'CREATE TABLE "{table.name}" ({", ".join(columns)})')


def _load_csv(conn: sqlite3.Connection, table: TableSchema, seed_data_dir: Path) -> int:
    """Load `<table.name>.csv` into the just-created table, if it exists.

    Returns:
        The number of rows loaded (0 when the CSV is missing, which is
        expected for tables added by a proposed schema version that has no
        seed data yet).
    """
    path = seed_data_dir / f"{table.name}.csv"
    if not path.exists():
        return 0

    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        return 0

    columns = [c.name for c in table.columns if c.name in rows[0]]
    if not columns:
        return 0

    placeholders = ", ".join("?" for _ in columns)
    column_list = ", ".join(f'"{c}"' for c in columns)
    values = [[row.get(c) for c in columns] for row in rows]
    conn.executemany(
        f'INSERT INTO "{table.name}" ({column_list}) VALUES ({placeholders})', values
    )
    return len(values)


def build_sandbox(version: SchemaVersion, seed_data_dir: Path) -> sqlite3.Connection:
    """Build an in-memory SQLite database matching `version`, seeded from CSVs.

    Args:
        version: The schema version to materialise (normally the baseline).
        seed_data_dir: Directory holding `<table>.csv` files, one per table.

    Returns:
        An open `sqlite3.Connection`. Callers own its lifecycle and must
        close it.
    """
    conn = sqlite3.connect(":memory:")
    loaded = 0
    for table in version.tables:
        _create_table(conn, table)
        loaded += _load_csv(conn, table, seed_data_dir)
    conn.commit()
    logger.debug(
        "sandbox_built",
        extra={"version": version.version, "tables": len(version.tables), "rows": loaded},
    )
    return conn


#: Change types whose effect on a live table is a destructive, in-place DDL
#: statement -- exactly what production runs before consumers are migrated.
_DESTRUCTIVE_TYPES = {
    ChangeType.COLUMN_RENAMED,
    ChangeType.COLUMN_REMOVED,
    ChangeType.TABLE_RENAMED,
    ChangeType.TABLE_REMOVED,
}


def _ddl_for_change(change: SchemaChange) -> str | None:
    """Return the literal SQLite DDL statement one destructive change implies.

    Only the change types production actually applies in place are handled;
    additive changes (new column/table) do not threaten existing consumers so
    the proof engine has nothing to demonstrate for them.
    """
    if change.change_type is ChangeType.COLUMN_RENAMED and change.column:
        old_name = str(change.old_value or "")
        if not old_name:
            return None
        return f'ALTER TABLE "{change.table}" RENAME COLUMN "{old_name}" TO "{change.column}"'
    if change.change_type is ChangeType.COLUMN_REMOVED and change.column:
        return f'ALTER TABLE "{change.table}" DROP COLUMN "{change.column}"'
    if change.change_type is ChangeType.TABLE_RENAMED:
        old_name = str(change.old_value or "")
        if not old_name:
            return None
        return f'ALTER TABLE "{old_name}" RENAME TO "{change.table}"'
    if change.change_type is ChangeType.TABLE_REMOVED:
        return f'DROP TABLE "{change.table}"'
    return None


def apply_schema_change(conn: sqlite3.Connection, diff: SchemaDiff) -> list[str]:
    """Apply every destructive change in `diff` to a sandbox, in place.

    Mirrors what happens in production: the table is altered, but nothing
    downstream is migrated. Non-destructive changes (additions, type/nullability
    tweaks that SQLite does not enforce anyway) are intentionally skipped.

    Args:
        conn: An open sandbox connection, normally from `build_sandbox`.
        diff: The proposed schema change.

    Returns:
        The DDL statements actually executed, for inclusion in the proof.
    """
    applied: list[str] = []
    for change in diff.changes:
        if change.change_type not in _DESTRUCTIVE_TYPES:
            continue
        ddl = _ddl_for_change(change)
        if ddl is None:
            continue
        try:
            conn.execute(ddl)
            applied.append(ddl)
        except sqlite3.Error as exc:  # pragma: no cover - defensive
            logger.warning("sandbox_ddl_failed", extra={"ddl": ddl, "error": str(exc)})
    conn.commit()
    return applied
