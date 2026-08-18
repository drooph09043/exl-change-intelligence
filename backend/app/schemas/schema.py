"""Schema-version and diff DTOs (CONTRACTS.md §2.3).

`app.domain.models.SchemaDiff` exposes ``summary_counts`` as a *method*, which
Pydantic does not serialise. `SchemaDiffResponse` is the wire shape the frontend
declares, with that value materialised as a field.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.models import ColumnDefinition, SchemaChange, SchemaDiff, SchemaVersion


class SchemaVersionSummary(BaseModel):
    """One row of ``GET /api/schema/versions``.

    Attributes:
        version: Version identifier, e.g. ``v1``.
        description: Human summary of what the version represents.
        table_count: Number of tables in the version.
        column_count: Total number of columns across every table.
        created_at: When the version was declared.
    """

    version: str
    description: str | None = None
    table_count: int = 0
    column_count: int = 0
    created_at: datetime

    @classmethod
    def from_domain(cls, version: SchemaVersion) -> SchemaVersionSummary:
        """Build a summary row from a full schema version."""
        return cls(
            version=version.version,
            description=version.description,
            table_count=len(version.tables),
            column_count=sum(len(t.columns) for t in version.tables),
            created_at=version.created_at,
        )


class SchemaAnalyzeRequest(BaseModel):
    """Body of ``POST /api/schema/analyze``.

    Either the ``*_version`` pair (resolved against the catalog) or the
    ``*_schema`` pair (inline, ad-hoc comparison) must be supplied.
    """

    from_version: str | None = None
    to_version: str | None = None
    from_schema: SchemaVersion | None = None
    to_schema: SchemaVersion | None = None


class SchemaDiffResponse(BaseModel):
    """The wire shape of a schema diff.

    Attributes:
        from_version: Baseline version identifier.
        to_version: Proposed version identifier.
        generated_at: When the diff was computed.
        changes: Every atomic difference, in diff-engine order.
        summary_counts: Change counts keyed by `ChangeType` value; only the
            types actually present are included.
    """

    from_version: str
    to_version: str
    generated_at: datetime
    changes: list[SchemaChange] = Field(default_factory=list)
    summary_counts: dict[str, int] = Field(default_factory=dict)

    @classmethod
    def from_domain(cls, diff: SchemaDiff) -> SchemaDiffResponse:
        """Materialise `SchemaDiff.summary_counts()` into a serialisable field."""
        return cls(
            from_version=diff.from_version,
            to_version=diff.to_version,
            generated_at=diff.generated_at,
            changes=list(diff.changes),
            summary_counts=diff.summary_counts(),
        )


# --------------------------------------------------------------------------- #
# Draft editing (V2 workstream A)
# --------------------------------------------------------------------------- #


class CreateDraftRequest(BaseModel):
    """Body of ``POST /api/schema/versions``.

    Attributes:
        from_version: Version to branch from, e.g. ``v2``.
        version: Optional name for the draft. The draft suffix is added when
            missing, so a caller cannot create an immutable version by accident.
        description: Optional description for the draft.
    """

    from_version: str
    version: str | None = None
    description: str | None = None


class AddColumnRequest(BaseModel):
    """Body of ``POST /api/schema/versions/{version}/tables/{table}/columns``."""

    column: ColumnDefinition


class UpdateColumnRequest(BaseModel):
    """Body of ``PATCH .../columns/{column}``.

    Only the supplied fields change. Passing ``name`` renames the column, which
    is the case the platform exists to analyse.
    """

    name: str | None = None
    data_type: str | None = None
    nullable: bool | None = None
    primary_key: bool | None = None
    unique: bool | None = None
    default: str | None = None
    foreign_key: str | None = None
    description: str | None = None
    pii: bool | None = None
    tags: list[str] | None = None

    def changes(self) -> dict[str, object]:
        """Return only the fields the caller actually supplied."""
        return self.model_dump(exclude_unset=True)


class PublishDraftRequest(BaseModel):
    """Body of ``POST /api/schema/versions/{version}/publish``."""

    as_version: str | None = None


class SchemaMutationResponse(BaseModel):
    """The wire shape of one applied or previewed catalog mutation.

    Attributes:
        kind: Which operation ran.
        version: Draft that was modified.
        table: Table the mutation targeted.
        column: Column name after the mutation.
        before: The column as it was, absent for an addition.
        after: The column as it now is, absent for a drop.
        dry_run: ``True`` when nothing was written to disk.
        summary: One-line human description of the change.
        diff: Diff of the draft against the version it was branched from, so a
            caller sees the blast radius of what it just did without a second
            round trip. Absent on a dry run against an unknown baseline.
    """

    kind: str
    version: str
    table: str
    column: str
    before: ColumnDefinition | None = None
    after: ColumnDefinition | None = None
    dry_run: bool = False
    summary: str
    diff: SchemaDiffResponse | None = None
