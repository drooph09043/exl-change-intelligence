"""Lineage DTOs (CONTRACTS.md §2.4).

`LineageNode`, `LineageEdge`, `LineageGraph` and `ImpactedAsset` already match
the frontend declarations exactly, so they are re-exported from the domain layer
rather than duplicated. Only the node-neighbours envelope needs a DTO.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.models import ImpactedAsset, LineageEdge, LineageGraph, LineageNode

__all__ = [
    "ImpactedAsset",
    "LineageEdge",
    "LineageGraph",
    "LineageNode",
    "NodeNeighbors",
]


class NodeNeighbors(BaseModel):
    """Response of ``GET /api/lineage/node/{node_id}``.

    Attributes:
        node: The requested node.
        upstream: Nodes with an edge pointing *into* `node`.
        downstream: Nodes reachable by one outgoing edge from `node`.
    """

    node: LineageNode
    upstream: list[LineageNode] = Field(default_factory=list)
    downstream: list[LineageNode] = Field(default_factory=list)
