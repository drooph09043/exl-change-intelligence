"""Schema version and diff routes (CONTRACTS.md §2.3).

Read routes serve the catalog as loaded. The draft-editing routes below are the
platform's only write path into `metadata/schemas/`; every one of them targets a
draft, never a published version, so the shipped `v1 -> v2` baseline stays
reproducible. After each successful mutation the catalog cache is refreshed and
the lineage graph rebuilt, so the next read reflects the edit.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import get_catalog_dep, get_request_actor, require_role
from app.core.exceptions import ValidationError
from app.core.logging import get_logger
from app.domain.catalog import Catalog
from app.domain.enums import UserRole
from app.domain.models import SchemaVersion
from app.engines.diff_engine import SchemaDiffEngine
from app.schemas.schema import (
    AddColumnRequest,
    CreateDraftRequest,
    PublishDraftRequest,
    SchemaAnalyzeRequest,
    SchemaDiffResponse,
    SchemaMutationResponse,
    SchemaVersionSummary,
    UpdateColumnRequest,
)
from app.services.catalog_writer import CatalogWriter, SchemaMutation
from app.services.events import EventType, PlatformEvent, get_event_bus

logger = get_logger(__name__)

router = APIRouter(prefix="/schema", tags=["schema"])

#: Roles permitted to edit the catalog. Analysts and viewers keep read access.
_EDITOR_ROLES = (UserRole.ADMIN, UserRole.DATA_ENGINEER)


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


# --------------------------------------------------------------------------- #
# Draft editing (V2 workstream A)
# --------------------------------------------------------------------------- #


def _refresh_platform() -> None:
    """Reload the catalog and rebuild the lineage graph after a write.

    Both are process-wide singletons previously built only at startup, so
    without this a mutation would not be visible until restart.
    `populate_graph_store` clears before rebuilding, so repeat calls are safe.

    A graph rebuild failure is logged rather than raised: the write already
    succeeded, and failing the request would misreport a change that landed.
    """
    from app.adapters.graph.factory import get_graph_store
    from app.services.catalog import get_catalog
    from app.services.graph_builder import populate_graph_store

    catalog = get_catalog(refresh=True)
    try:
        populate_graph_store(get_graph_store(), catalog)
    except Exception as exc:  # noqa: BLE001 - the write already landed
        logger.error("graph_rebuild_after_mutation_failed", extra={"error": str(exc)})


def _mutation_response(
    mutation: SchemaMutation, *, baseline: str | None
) -> SchemaMutationResponse:
    """Shape a mutation for the wire, attaching a diff against its baseline."""
    diff: SchemaDiffResponse | None = None
    if baseline:
        try:
            from app.services.catalog import get_catalog

            diff = _diff(get_catalog().version(baseline), mutation.schema_version)
        except Exception as exc:  # noqa: BLE001 - the diff is a convenience
            logger.warning(
                "mutation_diff_failed",
                extra={"baseline": baseline, "error": str(exc)},
            )
    return SchemaMutationResponse(
        kind=mutation.kind,
        version=mutation.version,
        table=mutation.table,
        column=mutation.column,
        before=mutation.before,
        after=mutation.after,
        dry_run=mutation.dry_run,
        summary=mutation.summary,
        diff=diff,
    )


def _live_impact(version: str) -> dict[str, object]:
    """Compute the impact overlay for `version` against the live baseline.

    This is what makes the lineage canvas react to an edit. The graph itself
    materialises the baseline, so its topology does not change when a draft is
    edited -- what changes is which nodes are impacted and how the change
    scores. Both come from the deterministic engines, never from a model, so
    the number the canvas shows is the same one the deployment gate uses.

    Returns:
        Event fields describing the overlay, or an empty mapping when the
        impact could not be computed (a malformed draft, an empty catalog).
        A failure here must not fail the write that triggered it.
    """
    from app.adapters.graph.factory import get_graph_store
    from app.engines.impact_engine import ImpactEngine
    from app.engines.risk_engine import RiskEngine
    from app.services.catalog import get_catalog

    try:
        catalog = get_catalog()
        baseline = catalog.baseline_version()
        if baseline.version == version:
            return {"baseline": baseline.version}

        diff = SchemaDiffEngine().diff(baseline, catalog.version(version))
        impacted = ImpactEngine(get_graph_store(), catalog).analyse(diff)
        risk = RiskEngine().assess(diff, impacted, catalog)
        return {
            "baseline": baseline.version,
            "impacted_node_ids": [asset.node.id for asset in impacted],
            "impacted_count": len(impacted),
            "risk_score": risk.score,
            "risk_level": risk.level.value,
        }
    except Exception as exc:  # noqa: BLE001 - the write already landed
        logger.warning("live_impact_failed", extra={"version": version, "error": str(exc)})
        return {}


def _publish(
    event_type: EventType, *, version: str, summary: str, **fields: object
) -> None:
    """Fan out a change event to every connected browser.

    Never raises: a dropped notification degrades live updates to "refresh the
    page", which is strictly better than failing a write that already
    succeeded on disk.
    """
    try:
        get_event_bus().publish(
            PlatformEvent(
                type=event_type,
                version=version,
                summary=summary,
                **{**_live_impact(version), **fields},  # type: ignore[arg-type]
            )
        )
    except Exception as exc:  # noqa: BLE001 - notification is best effort
        logger.warning("event_publish_failed", extra={"version": version, "error": str(exc)})


def _apply(
    mutation: SchemaMutation, *, actor: str, baseline: str | None
) -> SchemaMutationResponse:
    """Refresh the platform for a real write, announce it, and shape the response."""
    if not mutation.dry_run:
        _refresh_platform()
        logger.info(
            "schema_mutation_applied",
            extra={
                "actor": actor,
                "kind": mutation.kind,
                "version": mutation.version,
                "table": mutation.table,
                "column": mutation.column,
            },
        )
        _publish(
            "schema.mutated",
            version=mutation.version,
            summary=mutation.summary,
            table=mutation.table,
            column=mutation.column,
        )
    return _mutation_response(mutation, baseline=baseline)


@router.post(
    "/versions",
    response_model=SchemaVersion,
    status_code=status.HTTP_201_CREATED,
    summary="Branch an editable draft from an existing version",
)
def create_draft(
    payload: CreateDraftRequest,
    actor: str = Depends(get_request_actor),
    _: object = Depends(require_role(*_EDITOR_ROLES)),
) -> SchemaVersion:
    """Create a draft copy of a version that can then be edited.

    Published versions are immutable, so this is the entry point for every
    catalog change.

    Raises:
        NotFoundError: When `from_version` does not exist.
        ConflictError: When the target draft already exists.
    """
    draft = CatalogWriter().create_draft(
        payload.from_version,
        version=payload.version,
        description=payload.description,
    )
    _refresh_platform()
    logger.info(
        "schema_draft_created_via_api",
        extra={"actor": actor, "version": draft.version, "from": payload.from_version},
    )
    _publish(
        "schema.draft_created",
        version=draft.version,
        summary=f"Draft {draft.version} branched from {payload.from_version}",
    )
    return draft


@router.post(
    "/versions/{version}/tables/{table}/columns",
    response_model=SchemaMutationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a column to a draft",
)
def add_column(
    version: str,
    table: str,
    payload: AddColumnRequest,
    baseline: str | None = Query(
        default=None, description="Version to diff the result against, e.g. v2"
    ),
    dry_run: bool = Query(
        default=False, description="Compute the result without writing it"
    ),
    actor: str = Depends(get_request_actor),
    _: object = Depends(require_role(*_EDITOR_ROLES)),
) -> SchemaMutationResponse:
    """Add a column, or preview the addition when ``dry_run`` is set.

    Raises:
        ValidationError: When `version` is a published version.
        ConflictError: When the column already exists.
        NotFoundError: When the draft or table does not exist.
    """
    mutation = CatalogWriter().add_column(
        version, table, payload.column, dry_run=dry_run
    )
    return _apply(mutation, actor=actor, baseline=baseline)


@router.patch(
    "/versions/{version}/tables/{table}/columns/{column}",
    response_model=SchemaMutationResponse,
    summary="Rename or redefine a column in a draft",
)
def update_column(
    version: str,
    table: str,
    column: str,
    payload: UpdateColumnRequest,
    baseline: str | None = Query(
        default=None, description="Version to diff the result against, e.g. v2"
    ),
    dry_run: bool = Query(
        default=False, description="Compute the result without writing it"
    ),
    actor: str = Depends(get_request_actor),
    _: object = Depends(require_role(*_EDITOR_ROLES)),
) -> SchemaMutationResponse:
    """Change a column's definition, including renaming it.

    Raises:
        ValidationError: When `version` is published or no changes were sent.
        ConflictError: When a rename collides with an existing column.
        NotFoundError: When the draft, table or column does not exist.
    """
    mutation = CatalogWriter().update_column(
        version, table, column, payload.changes(), dry_run=dry_run
    )
    return _apply(mutation, actor=actor, baseline=baseline)


@router.delete(
    "/versions/{version}/tables/{table}/columns/{column}",
    response_model=SchemaMutationResponse,
    summary="Drop a column from a draft",
)
def drop_column(
    version: str,
    table: str,
    column: str,
    baseline: str | None = Query(
        default=None, description="Version to diff the result against, e.g. v2"
    ),
    dry_run: bool = Query(
        default=False, description="Compute the result without writing it"
    ),
    actor: str = Depends(get_request_actor),
    _: object = Depends(require_role(*_EDITOR_ROLES)),
) -> SchemaMutationResponse:
    """Remove a column, or preview the removal when ``dry_run`` is set.

    Raises:
        ValidationError: When `version` is a published version.
        NotFoundError: When the draft, table or column does not exist.
    """
    mutation = CatalogWriter().drop_column(version, table, column, dry_run=dry_run)
    return _apply(mutation, actor=actor, baseline=baseline)


@router.post(
    "/versions/{version}/publish",
    response_model=SchemaVersion,
    summary="Promote a draft to an immutable published version",
)
def publish_draft(
    version: str,
    payload: PublishDraftRequest | None = None,
    actor: str = Depends(get_request_actor),
    _: object = Depends(require_role(*_EDITOR_ROLES)),
) -> SchemaVersion:
    """Publish a draft under its final name and remove the draft file.

    Raises:
        ValidationError: When `version` is not a draft.
        ConflictError: When the published name already exists.
    """
    published = CatalogWriter().publish(
        version, as_version=payload.as_version if payload else None
    )
    _refresh_platform()
    logger.info(
        "schema_draft_published_via_api",
        extra={"actor": actor, "draft": version, "version": published.version},
    )
    _publish(
        "schema.draft_published",
        version=published.version,
        summary=f"Draft {version} published as {published.version}",
    )
    return published


@router.delete(
    "/versions/{version}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Discard a draft",
)
def discard_draft(
    version: str,
    actor: str = Depends(get_request_actor),
    _: object = Depends(require_role(*_EDITOR_ROLES)),
) -> Response:
    """Delete a draft version. Published versions cannot be deleted.

    Raises:
        ValidationError: When `version` is not a draft.
        NotFoundError: When the draft does not exist.
    """
    CatalogWriter().discard(version)
    _refresh_platform()
    logger.info(
        "schema_draft_discarded_via_api", extra={"actor": actor, "version": version}
    )
    _publish(
        "schema.draft_discarded",
        version=version,
        summary=f"Draft {version} discarded",
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
