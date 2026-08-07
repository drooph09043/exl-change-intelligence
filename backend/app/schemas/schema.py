"""Schema-version and diff DTOs (CONTRACTS.md §2.3).

`app.domain.models.SchemaDiff` exposes ``summary_counts`` as a *method*, which
Pydantic does not serialise. `SchemaDiffResponse` is the wire shape the frontend
declares, with that value materialised as a field.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.models import SchemaChange, SchemaDiff, SchemaVersion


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
