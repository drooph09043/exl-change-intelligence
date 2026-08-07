"""Lineage graph traversal routes (CONTRACTS.md §2.4).

Node ids follow the convention in CONTRACTS.md §1.7 (``table:customers``,
``column:customers.age``); the colon is legal in a path segment, so ids are
accepted verbatim.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_impact_engine, get_lineage_service
from app.domain.models import ImpactedAsset, LineageGraph
from app.schemas.lineage import NodeNeighbors
from app.services.lineage_service import LineageService

router = APIRouter(prefix="/lineage", tags=["lineage"])

#: Ceiling on caller-supplied traversal depth; the service clamps again.
MAX_DEPTH = 12


def _split_csv(value: str | None) -> list[str] | None:
    """Split a comma-separated query parameter into a clean list."""
    if not value:
        return None
    parts = [item.strip() for item in value.split(",") if item.strip()]
    return parts or None


@router.get(
    "/graph",
    response_model=LineageGraph,
    summary="Fetch the whole lineage graph, optionally filtered",
)
def graph(
    asset_types: str | None = Query(
        default=None, description="Comma-separated AssetType values, e.g. table,dashboard"
    ),
    domain: str | None = Query(default=None, description="Restrict to one business domain"),
    service: LineageService = Depends(get_lineage_service),
) -> LineageGraph:
    """Return every node and edge the filters admit."""
    return service.graph(asset_types=_split_csv(asset_types), domain=domain)


@router.get(
    "/node/{node_id:path}",
    response_model=NodeNeighbors,
    summary="Fetch one node with its immediate neighbours",
)
def node(
    node_id: str,
    service: LineageService = Depends(get_lineage_service),
) -> NodeNeighbors:
    """Return a node plus its direct upstream and downstream neighbours.

    Raises:
        NotFoundError: When the node does not exist.
    """
    detail: dict[str, Any] = service.node_detail(node_id)
    return NodeNeighbors.model_validate(detail)


@router.get(
    "/downstream/{node_id:path}",
    response_model=LineageGraph,
    summary="Everything that would break if this node changed",
)
def downstream(
    node_id: str,
    depth: int = Query(default=5, ge=1, le=MAX_DEPTH),
    service: LineageService = Depends(get_lineage_service),
) -> LineageGraph:
    """Return the subgraph reachable by following outgoing edges.

    Raises:
        NotFoundError: When the node does not exist.
    """
    return service.downstream(node_id, depth=depth)


@router.get(
    "/upstream/{node_id:path}",
    response_model=LineageGraph,
    summary="Everything this node depends on",
)
def upstream(
    node_id: str,
    depth: int = Query(default=5, ge=1, le=MAX_DEPTH),
    service: LineageService = Depends(get_lineage_service),
) -> LineageGraph:
    """Return the subgraph reachable by following incoming edges.

    Raises:
        NotFoundError: When the node does not exist.
    """
    return service.upstream(node_id, depth=depth)


@router.get(
    "/impact/{node_id:path}",
    response_model=list[ImpactedAsset],
    summary="Score the blast radius of a single node",
)
def impact(
    node_id: str,
    depth: int = Query(default=10, ge=1, le=MAX_DEPTH),
    service: LineageService = Depends(get_lineage_service),
    engine: Any = Depends(get_impact_engine),
) -> list[ImpactedAsset]:
    """Return every downstream asset, scored and sorted by impact.

    Raises:
        NotFoundError: When the node does not exist.
    """
    service.node(node_id)  # existence check produces a clean 404
    return engine.analyse_node(node_id, max_depth=depth)
