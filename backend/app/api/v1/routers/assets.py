"""Asset-explorer routes (CONTRACTS.md §2.7): a paginated view of the lineage graph.

The asset list, its facets and its detail view are all projections of the
`GraphStore` -- there is no separate asset table, so these routes build directly
on the lineage service's primitives rather than a parallel model.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Query

from app.adapters.graph.base import GraphStore
from app.api.deps import get_db, get_graph_store_dep
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.domain.models import LineageNode
from app.schemas.assets import AssetDetail, AssetFacets, AssetPage, FacetValue

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

router = APIRouter(prefix="/assets", tags=["assets"])

#: Traversal ceiling used to size the upstream/downstream counts on the detail view.
_COUNT_DEPTH = 10


def _paginate(items: list[LineageNode], *, page: int, page_size: int) -> AssetPage:
    """Slice a full result set into one page, per CONTRACTS.md §2.7."""
    page = max(1, page)
    page_size = max(1, min(page_size, 200))
    start = (page - 1) * page_size
    return AssetPage(
        items=items[start : start + page_size],
        total=len(items),
        page=page,
        page_size=page_size,
    )


@router.get(
    "",
    response_model=AssetPage,
    summary="Search and page through every lineage asset",
)
def list_assets(
    type: str | None = Query(default=None, description="Restrict to one AssetType value"),
    criticality: str | None = Query(default=None, description="Restrict to one Criticality"),
    domain: str | None = Query(default=None, description="Restrict to one business domain"),
    q: str | None = Query(default=None, description="Free-text search over name/description"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    store: GraphStore = Depends(get_graph_store_dep),
) -> AssetPage:
    """Return one page of assets matching every supplied filter."""
    nodes = store.list_nodes(
        asset_types=[type] if type else None,
        domain=domain,
        criticality=criticality,
        search=q,
    )
    return _paginate(nodes, page=page, page_size=page_size)


@router.get(
    "/facets",
    response_model=AssetFacets,
    summary="Filter-sidebar contents: distinct values and their counts",
)
def facets(store: GraphStore = Depends(get_graph_store_dep)) -> AssetFacets:
    """Return every distinct filterable value across the whole graph."""
    nodes = store.list_nodes()

    def _tally(values: list[str | None]) -> list[FacetValue]:
        counts: dict[str, int] = {}
        for value in values:
            if value:
                counts[value] = counts.get(value, 0) + 1
        return [
            FacetValue(value=key, count=count)
            for key, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

    return AssetFacets(
        types=_tally([node.asset_type.value for node in nodes]),
        domains=_tally([node.domain for node in nodes]),
        criticalities=_tally([node.criticality.value for node in nodes]),
        owners=_tally([node.owner for node in nodes]),
    )


def _related_report_ids(node_id: str, session: "Session") -> list[str]:
    """Best-effort search for recent change reports whose blast radius includes `node_id`.

    Never raises: an asset detail view degrades to an empty list rather than a
    500 when persistence is unavailable or a stored report fails to rehydrate.
    """
    try:
        from app.db.repositories import ChangeReportRepository
    except ImportError:
        return []
    try:
        repo = ChangeReportRepository(session)
        related: list[str] = []
        for row in repo.list_summaries(limit=50):
            report = repo.get(row["report_id"])
            if report is not None and any(a.node.id == node_id for a in report.impacted_assets):
                related.append(report.report_id)
        return related
    except Exception as exc:  # noqa: BLE001 - this lookup must never fail the request
        logger.warning("related_reports_lookup_failed", extra={"error": str(exc)})
        return []


@router.get(
    "/{asset_id:path}",
    response_model=AssetDetail,
    summary="Fetch one asset with its blast-radius counts and related reports",
)
def get_asset(
    asset_id: str,
    store: GraphStore = Depends(get_graph_store_dep),
    session: "Session" = Depends(get_db),
) -> AssetDetail:
    """Return an asset's node plus lineage counts and related report ids.

    Raises:
        NotFoundError: When the asset does not exist.
    """
    node = store.get_node(asset_id)
    if node is None:
        raise NotFoundError(f"Asset '{asset_id}' was not found.", detail={"asset_id": asset_id})

    upstream = store.upstream(asset_id, max_depth=_COUNT_DEPTH)
    downstream = store.downstream(asset_id, max_depth=_COUNT_DEPTH)
    return AssetDetail(
        node=node,
        upstream_count=len([n for n in upstream.nodes if n.id != asset_id]),
        downstream_count=len([n for n in downstream.nodes if n.id != asset_id]),
        related_report_ids=_related_report_ids(asset_id, session),
    )
