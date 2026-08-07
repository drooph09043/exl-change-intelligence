"""Schema version and diff routes (CONTRACTS.md §2.3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_catalog_dep
from app.core.exceptions import ValidationError
from app.domain.catalog import Catalog
from app.domain.models import SchemaVersion
from app.engines.diff_engine import SchemaDiffEngine
from app.schemas.schema import (
    SchemaAnalyzeRequest,
    SchemaDiffResponse,
    SchemaVersionSummary,
)

router = APIRouter(prefix="/schema", tags=["schema"])


def _diff(old: SchemaVersion, new: SchemaVersion) -> SchemaDiffResponse:
    """Run the deterministic diff engine and shape the result for the wire."""
    return SchemaDiffResponse.from_domain(SchemaDiffEngine().diff(old, new))


@router.get(
    "/versions",
    response_model=list[SchemaVersionSummary],
    summary="List every schema version in the catalog",
)
def list_versions(catalog: Catalog = Depends(get_catalog_dep)) -> list[SchemaVersionSummary]:
    """Return one summary row per loaded schema version, oldest first."""
    return [
        SchemaVersionSummary.from_domain(catalog.version(name))
        for name in catalog.version_names()
    ]


@router.get(
    "/diff",
    response_model=SchemaDiffResponse,
    summary="Diff two catalog schema versions",
)
def diff_versions(
    from_version: str = Query(alias="from", description="Baseline version, e.g. v1"),
    to_version: str = Query(alias="to", description="Proposed version, e.g. v2"),
    catalog: Catalog = Depends(get_catalog_dep),
) -> SchemaDiffResponse:
    """Compare two named versions.

    Raises:
        NotFoundError: When either version is absent from the catalog.
    """
    return _diff(catalog.version(from_version), catalog.version(to_version))


@router.post(
    "/analyze",
    response_model=SchemaDiffResponse,
    summary="Diff two versions by name, or two inline schemas",
)
def analyze(
    payload: SchemaAnalyzeRequest,
    catalog: Catalog = Depends(get_catalog_dep),
) -> SchemaDiffResponse:
    """Diff either a named version pair or an ad-hoc inline schema pair.

    Args:
        payload: Supply ``from_version``/``to_version`` to compare catalog
            versions, or ``from_schema``/``to_schema`` to compare schemas the
            client holds in memory.
        catalog: Loaded enterprise metadata.

    Raises:
        ValidationError: When neither complete pair was supplied.
        NotFoundError: When a named version is absent from the catalog.
    """
    if payload.from_schema is not None and payload.to_schema is not None:
        return _diff(payload.from_schema, payload.to_schema)
    if payload.from_version and payload.to_version:
        return _diff(catalog.version(payload.from_version), catalog.version(payload.to_version))
    raise ValidationError(
        "Supply either from_version and to_version, or from_schema and to_schema.",
        detail={"received": sorted(payload.model_dump(exclude_none=True))},
    )


@router.get(
    "/versions/{version}",
    response_model=SchemaVersion,
    summary="Fetch one full schema version",
)
def get_version(version: str, catalog: Catalog = Depends(get_catalog_dep)) -> SchemaVersion:
    """Return every table and column of a named version.

    Raises:
        NotFoundError: When the version is absent from the catalog.
    """
    return catalog.version(version)
