"""Asset-explorer DTOs (CONTRACTS.md §2.7).

The asset list is a projection of the lineage graph, so pages carry
`LineageNode` rows directly rather than a parallel asset model.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.models import LineageNode
from app.schemas.common import Page

__all__ = ["AssetDetail", "AssetFacets", "AssetPage", "FacetValue"]

#: One page of ``GET /api/assets``.
AssetPage = Page[LineageNode]


class AssetDetail(BaseModel):
    """Response of ``GET /api/assets/{asset_id}``.

    Attributes:
        node: The asset itself.
        upstream_count: Distinct nodes this asset transitively depends on.
        downstream_count: Distinct nodes that transitively depend on it.
        related_report_ids: Change reports whose blast radius includes it.
    """

    node: LineageNode
    upstream_count: int = 0
    downstream_count: int = 0
    related_report_ids: list[str] = Field(default_factory=list)


class FacetValue(BaseModel):
    """One selectable filter value and how many assets carry it."""

    value: str
    count: int = 0


class AssetFacets(BaseModel):
    """Response of ``GET /api/assets/facets``: the filter sidebar's contents."""

    types: list[FacetValue] = Field(default_factory=list)
    domains: list[FacetValue] = Field(default_factory=list)
    criticalities: list[FacetValue] = Field(default_factory=list)
    owners: list[FacetValue] = Field(default_factory=list)
