"""Mutation of the on-disk metadata catalog.

`CatalogLoader` reads `metadata/schemas/*.json`; this module is its writing
counterpart. It exists so that a schema change can originate from the product
-- a UI edit, or a chat-proposed change a human approved -- rather than only
from someone hand-editing JSON before the process starts.

Three rules keep that safe:

* **Published versions are immutable.** Every edit targets a draft. `v1` and
  `v2` are the shipped demo baseline and can never be mutated in place, so the
  reference change report stays reproducible forever.
* **Writes are atomic.** Each file is written to a sibling temp file and then
  `os.replace`d, which is atomic on POSIX and on Windows. A crash mid-write
  leaves the previous version intact rather than a truncated catalog that would
  stop the platform from starting.
* **Every mutation can be previewed.** All four mutating operations accept
  `dry_run=True` and return exactly what they would have written without
  touching disk. This is what lets an agent *propose* a change for a human to
  approve, rather than performing it.

The writer deliberately knows nothing about the lineage graph or the LLM. It
edits files and returns the result; refreshing the catalog cache and rebuilding
the graph is the caller's job (see `app.api.v1.routers.schema`).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.domain.models import (
    DRAFT_SUFFIX,
    ColumnDefinition,
    SchemaVersion,
    is_draft,
)

logger = get_logger(__name__)

#: Version names must be filesystem-safe: they become `<name>.json`. This also
#: blocks path traversal (`../../etc/passwd`) on a caller-supplied name.
_VERSION_NAME = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")

#: Fields of `ColumnDefinition` a caller may change through `update_column`.
#: `name` is included (that is a rename); everything else is structural.
_MUTABLE_COLUMN_FIELDS: frozenset[str] = frozenset(
    {
        "name",
        "data_type",
        "nullable",
        "primary_key",
        "unique",
        "default",
        "foreign_key",
        "description",
        "pii",
        "tags",
    }
)

MutationKind = Literal["add_column", "update_column", "drop_column"]


class SchemaMutation(BaseModel):
    """The outcome of one catalog mutation.

    Attributes:
        kind: Which operation ran.
        version: The draft version that was (or would be) modified.
        table: Table the mutation targeted.
        column: Column name the mutation targeted, after any rename.
        before: The column as it was, or `None` for an addition.
        after: The column as it now is, or `None` for a drop.
        dry_run: `True` when nothing was written to disk.
        schema_version: The full resulting version, so a caller can diff it
            against the baseline without re-reading the catalog.
    """

    kind: MutationKind
    version: str
    table: str
    column: str
    before: ColumnDefinition | None = None
    after: ColumnDefinition | None = None
    dry_run: bool = False
    schema_version: SchemaVersion

    @property
    def summary(self) -> str:
        """One-line human description, used for audit rows and chat replies."""
        target = f"{self.table}.{self.column}"
        if self.kind == "add_column":
            return f"Added column {target} to {self.version}"
        if self.kind == "drop_column":
            return f"Dropped column {target} from {self.version}"
        if self.before is not None and self.before.name != self.column:
            return f"Renamed {self.table}.{self.before.name} to {target} in {self.version}"
        return f"Updated column {target} in {self.version}"


class CatalogWriter:
    """Creates and edits draft schema versions on disk."""

    def __init__(
        self, metadata_dir: Path | None = None, *, settings: Settings | None = None
    ) -> None:
        """Initialise the writer.

        Args:
            metadata_dir: Directory holding the catalog. Defaults to the
                configured `metadata/` directory.
            settings: Settings override, primarily for tests.
        """
        self._settings = settings or get_settings()
        self._metadata_dir = metadata_dir or self._settings.metadata_dir

    @property
    def schema_dir(self) -> Path:
        """Directory holding one JSON file per schema version."""
        return self._metadata_dir / "schemas"

    # -- version lifecycle ---------------------------------------------------- #

    def create_draft(
        self,
        from_version: str,
        *,
        version: str | None = None,
        description: str | None = None,
    ) -> SchemaVersion:
        """Branch a new editable draft from an existing version.

        Args:
            from_version: The version to copy. May itself be a draft.
            version: Name for the new draft. Defaults to the next free
                `v<N>-draft`. A name without the draft suffix gets one, so a
                caller cannot accidentally create an immutable version.
            description: Description for the draft.

        Returns:
            The newly created draft.

        Raises:
            NotFoundError: When `from_version` does not exist.
            ConflictError: When the target draft already exists.
            ValidationError: When the requested name is not filesystem-safe.
        """
        source = self._read_version(from_version)
        if version is None:
            name = self._next_draft_name()
        else:
            # Validate what the caller actually sent before deriving from it:
            # an empty string is a caller error, not a request for the default.
            self._validate_version_name(version)
            name = version if is_draft(version) else f"{version}{DRAFT_SUFFIX}"
        self._validate_version_name(name)

        if self._path_for(name).exists():
            raise ConflictError(
                f"Draft '{name}' already exists.",
                detail={"version": name},
            )

        draft = source.model_copy(
            update={
                "version": name,
                "description": description
                or f"Draft branched from {source.version}.",
                "parent_version": source.version,
            },
            deep=True,
        )
        self._write_version(draft)
        logger.info(
            "schema_draft_created",
            extra={"version": name, "from_version": source.version},
        )
        return draft

    def publish(self, version: str, *, as_version: str | None = None) -> SchemaVersion:
        """Promote a draft to an immutable published version.

        Args:
            version: The draft to promote.
            as_version: Published name. Defaults to the draft name with the
                suffix removed.

        Returns:
            The published version.

        Raises:
            ValidationError: When `version` is not a draft.
            ConflictError: When the published name is already taken.
        """
        draft = self._read_draft(version)
        published_name = as_version or version[: -len(DRAFT_SUFFIX)]
        self._validate_version_name(published_name)

        if is_draft(published_name):
            raise ValidationError(
                "A published version name may not end with the draft suffix.",
                detail={"requested": published_name},
            )
        if self._path_for(published_name).exists():
            raise ConflictError(
                f"Version '{published_name}' already exists and is immutable.",
                detail={"version": published_name},
            )

        published = draft.model_copy(
            update={"version": published_name, "parent_version": None}, deep=True
        )
        self._write_version(published)
        self._path_for(version).unlink(missing_ok=True)
        logger.info(
            "schema_draft_published",
            extra={"draft": version, "version": published_name},
        )
        return published

    def discard(self, version: str) -> None:
        """Delete a draft.

        Args:
            version: The draft to delete.

        Raises:
            ValidationError: When `version` is not a draft.
            NotFoundError: When the draft does not exist.
        """
        self._read_draft(version)
        self._path_for(version).unlink(missing_ok=True)
        logger.info("schema_draft_discarded", extra={"version": version})

    # -- column mutations ------------------------------------------------------ #

    def add_column(
        self,
        version: str,
        table: str,
        column: ColumnDefinition,
        *,
        dry_run: bool = False,
    ) -> SchemaMutation:
        """Add a column to a table in a draft.

        Args:
            version: Draft to modify.
            table: Table to add to.
            column: The column to add.
            dry_run: When `True`, compute the result without writing.

        Returns:
            The mutation, including the resulting schema version.

        Raises:
            ConflictError: When the column already exists.
            NotFoundError: When the draft or table does not exist.
            ValidationError: When `version` is not a draft.
        """
        draft = self._read_draft(version)
        target = self._require_table(draft, table)

        if target.column(column.name) is not None:
            raise ConflictError(
                f"Column '{column.name}' already exists on '{target.name}'.",
                detail={"table": target.name, "column": column.name},
            )

        target.columns.append(column)
        return self._finish(
            draft,
            kind="add_column",
            table=target.name,
            column=column.name,
            before=None,
            after=column,
            dry_run=dry_run,
        )

    def update_column(
        self,
        version: str,
        table: str,
        column: str,
        changes: dict[str, Any],
        *,
        dry_run: bool = False,
    ) -> SchemaMutation:
        """Change one column's definition, including renaming it.

        Args:
            version: Draft to modify.
            table: Table owning the column.
            column: Current column name.
            changes: Field-name to new-value mapping. Unknown or unchangeable
                fields are rejected rather than silently ignored.
            dry_run: When `True`, compute the result without writing.

        Returns:
            The mutation, including the resulting schema version.

        Raises:
            ValidationError: When `changes` is empty or names an unknown field.
            ConflictError: When a rename collides with an existing column.
            NotFoundError: When the draft, table or column does not exist.
        """
        if not changes:
            raise ValidationError(
                "No changes were supplied.", detail={"table": table, "column": column}
            )

        unknown = sorted(set(changes) - _MUTABLE_COLUMN_FIELDS)
        if unknown:
            raise ValidationError(
                "Those column fields cannot be changed.",
                detail={"unknown": unknown, "allowed": sorted(_MUTABLE_COLUMN_FIELDS)},
            )

        draft = self._read_draft(version)
        target = self._require_table(draft, table)
        existing = self._require_column(target, column)
        before = existing.model_copy(deep=True)

        new_name = str(changes.get("name", existing.name))
        if new_name.lower() != existing.name.lower() and target.column(new_name) is not None:
            raise ConflictError(
                f"Cannot rename to '{new_name}': that column already exists on "
                f"'{target.name}'.",
                detail={"table": target.name, "column": new_name},
            )

        updated = existing.model_copy(update=changes, deep=True)
        # Re-validate: `model_copy` does not run validators, so a bad data_type
        # would otherwise reach disk and break the next catalog load.
        updated = ColumnDefinition.model_validate(updated.model_dump())
        target.columns[target.columns.index(existing)] = updated

        return self._finish(
            draft,
            kind="update_column",
            table=target.name,
            column=updated.name,
            before=before,
            after=updated,
            dry_run=dry_run,
        )

    def drop_column(
        self, version: str, table: str, column: str, *, dry_run: bool = False
    ) -> SchemaMutation:
        """Remove a column from a table in a draft.

        Args:
            version: Draft to modify.
            table: Table owning the column.
            column: Column to remove.
            dry_run: When `True`, compute the result without writing.

        Returns:
            The mutation, including the resulting schema version.

        Raises:
            NotFoundError: When the draft, table or column does not exist.
            ValidationError: When `version` is not a draft.
        """
        draft = self._read_draft(version)
        target = self._require_table(draft, table)
        existing = self._require_column(target, column)

        target.columns.remove(existing)
        return self._finish(
            draft,
            kind="drop_column",
            table=target.name,
            column=existing.name,
            before=existing,
            after=None,
            dry_run=dry_run,
        )

    # -- internals -------------------------------------------------------------- #

    def _finish(
        self,
        draft: SchemaVersion,
        *,
        kind: MutationKind,
        table: str,
        column: str,
        before: ColumnDefinition | None,
        after: ColumnDefinition | None,
        dry_run: bool,
    ) -> SchemaMutation:
        """Persist the mutated draft unless this is a dry run, and describe it."""
        if not dry_run:
            self._write_version(draft)
            logger.info(
                "schema_mutated",
                extra={
                    "kind": kind,
                    "version": draft.version,
                    "table": table,
                    "column": column,
                },
            )
        return SchemaMutation(
            kind=kind,
            version=draft.version,
            table=table,
            column=column,
            before=before,
            after=after,
            dry_run=dry_run,
            schema_version=draft,
        )

    def _path_for(self, version: str) -> Path:
        """Return the JSON file backing a version."""
        self._validate_version_name(version)
        return self.schema_dir / f"{version}.json"

    @staticmethod
    def _validate_version_name(version: str) -> None:
        """Reject names that are unsafe as filenames.

        Raises:
            ValidationError: When the name is empty, over-long, or contains
                path separators.
        """
        if not _VERSION_NAME.match(version or ""):
            raise ValidationError(
                "Version names may contain only letters, digits, dot, underscore "
                "and hyphen.",
                detail={"version": version},
            )

    def _read_version(self, version: str) -> SchemaVersion:
        """Load one version from disk.

        Raises:
            NotFoundError: When the file is absent.
            ValidationError: When the file is not a valid schema version.
        """
        path = self._path_for(version)
        if not path.exists():
            raise NotFoundError(
                f"Schema version '{version}' does not exist.",
                detail={"version": version},
            )
        try:
            with path.open("r", encoding="utf-8") as handle:
                return SchemaVersion.model_validate(json.load(handle))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError(
                f"Schema version '{version}' could not be read.",
                detail={"version": version, "error": str(exc)},
            ) from exc

    def _read_draft(self, version: str) -> SchemaVersion:
        """Load a version and refuse if it is published.

        Raises:
            ValidationError: When the version is not a draft.
        """
        if not is_draft(version):
            raise ValidationError(
                f"Version '{version}' is published and immutable. Branch a draft "
                f"with POST /api/schema/versions and edit that instead.",
                detail={"version": version, "hint": f"{version}{DRAFT_SUFFIX}"},
            )
        return self._read_version(version)

    @staticmethod
    def _require_table(draft: SchemaVersion, table: str) -> Any:
        """Return a table or raise.

        Raises:
            NotFoundError: When the table is absent from the version.
        """
        found = draft.table(table)
        if found is None:
            raise NotFoundError(
                f"Table '{table}' does not exist in '{draft.version}'.",
                detail={"table": table, "available": draft.table_names},
            )
        return found

    @staticmethod
    def _require_column(table: Any, column: str) -> ColumnDefinition:
        """Return a column or raise.

        Raises:
            NotFoundError: When the column is absent from the table.
        """
        found = table.column(column)
        if found is None:
            raise NotFoundError(
                f"Column '{column}' does not exist on '{table.name}'.",
                detail={"column": column, "available": table.column_names},
            )
        return found

    def _next_draft_name(self) -> str:
        """Return the first unused `v<N>-draft` name."""
        existing = {p.stem for p in self.schema_dir.glob("*.json")}
        index = 1
        while f"v{index}{DRAFT_SUFFIX}" in existing:
            index += 1
        return f"v{index}{DRAFT_SUFFIX}"

    def _write_version(self, version: SchemaVersion) -> None:
        """Write a version to disk atomically.

        The temp file is created in the destination directory so that
        `os.replace` stays on one filesystem and therefore stays atomic.

        Raises:
            ValidationError: When the file cannot be written.
        """
        self.schema_dir.mkdir(parents=True, exist_ok=True)
        destination = self._path_for(version.version)
        payload = json.dumps(
            version.model_dump(mode="json", exclude_none=True), indent=2
        )

        handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.schema_dir,
            prefix=f".{version.version}.",
            suffix=".tmp",
            delete=False,
        )
        temp_path = Path(handle.name)
        try:
            with handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, destination)
        except OSError as exc:
            temp_path.unlink(missing_ok=True)
            raise ValidationError(
                f"Schema version '{version.version}' could not be written.",
                detail={"version": version.version, "error": str(exc)},
            ) from exc
