/**
 * Deterministic layered (Sugiyama-lite) layout for the lineage DAG.
 *
 * Intentionally dependency-free — no dagre, no elk. The graph is a data lineage
 * DAG (tables -> columns -> pipelines/APIs/models -> dashboards/KPIs), which is
 * shallow and wide, so a longest-path layering plus a couple of barycentre
 * ordering sweeps produces a clean, stable picture at 150+ nodes.
 *
 * Every step is deterministic: ties are always broken by node id, so the same
 * graph always renders identically across mounts, filters and re-fetches.
 */

import type { LineageEdge, LineageNode } from '@/types/api';

export interface LayoutPosition {
  x: number;
  y: number;
}

export interface LayoutOptions {
  /** Horizontal distance between layer origins. */
  columnGap?: number;
  /** Vertical distance between node origins inside a layer. */
  rowGap?: number;
}

export interface LayoutResult {
  positions: Record<string, LayoutPosition>;
  /** Node ids grouped by topological depth, ordered top-to-bottom. */
  layers: string[][];
  width: number;
  height: number;
}

export interface Adjacency {
  /** node id -> ids it feeds (outgoing). */
  downstream: Map<string, string[]>;
  /** node id -> ids that feed it (incoming). */
  upstream: Map<string, string[]>;
}

const DEFAULT_COLUMN_GAP = 320;
const DEFAULT_ROW_GAP = 104;
const MAX_ORDERING_SWEEPS = 4;

/** Builds both directions of the adjacency index in a single pass. */
export function buildAdjacency(nodes: LineageNode[], edges: LineageEdge[]): Adjacency {
  const downstream = new Map<string, string[]>();
  const upstream = new Map<string, string[]>();
  const known = new Set(nodes.map((n) => n.id));

  for (const node of nodes) {
    downstream.set(node.id, []);
    upstream.set(node.id, []);
  }

  for (const edge of edges) {
    if (!known.has(edge.source) || !known.has(edge.target)) continue;
    const out = downstream.get(edge.source);
    const inc = upstream.get(edge.target);
    if (out && !out.includes(edge.target)) out.push(edge.target);
    if (inc && !inc.includes(edge.source)) inc.push(edge.source);
  }

  for (const list of downstream.values()) list.sort();
  for (const list of upstream.values()) list.sort();

  return { downstream, upstream };
}

/**
 * Breadth-first closure over one direction of the adjacency index.
 * The root is included in the result; cycles terminate naturally via `seen`.
 */
export function collectReachable(
  rootIds: readonly string[],
  adjacency: Map<string, string[]>,
  maxDepth = Number.POSITIVE_INFINITY,
): Set<string> {
  const seen = new Set<string>(rootIds);
  let frontier = [...rootIds];
  let depth = 0;

  while (frontier.length > 0 && depth < maxDepth) {
    const next: string[] = [];
    for (const id of frontier) {
      for (const neighbour of adjacency.get(id) ?? []) {
        if (seen.has(neighbour)) continue;
        seen.add(neighbour);
        next.push(neighbour);
      }
    }
    frontier = next;
    depth += 1;
  }

  return seen;
}

/** Depth of every reachable node from `rootId`, keyed by node id (root = 0). */
export function depthsFrom(
  rootId: string,
  adjacency: Map<string, string[]>,
): Map<string, number> {
  const depths = new Map<string, number>([[rootId, 0]]);
  let frontier = [rootId];
  let depth = 0;

  while (frontier.length > 0) {
    const next: string[] = [];
    depth += 1;
    for (const id of frontier) {
      for (const neighbour of adjacency.get(id) ?? []) {
        if (depths.has(neighbour)) continue;
        depths.set(neighbour, depth);
        next.push(neighbour);
      }
    }
    frontier = next;
  }

  return depths;
}

/**
 * Assigns each node a layer index equal to its longest path from any source.
 * Cyclic remnants (a lineage graph should be acyclic, but never trust the wire)
 * are pinned to the deepest layer discovered rather than looping forever.
 */
function assignLayers(nodes: LineageNode[], adjacency: Adjacency): Map<string, number> {
  const layer = new Map<string, number>();
  const indegree = new Map<string, number>();

  for (const node of nodes) {
    layer.set(node.id, 0);
    indegree.set(node.id, (adjacency.upstream.get(node.id) ?? []).length);
  }

  // Kahn's algorithm, ids sorted so the traversal order is stable.
  const queue = nodes
    .filter((n) => (indegree.get(n.id) ?? 0) === 0)
    .map((n) => n.id)
    .sort();

  const settled = new Set<string>();
  while (queue.length > 0) {
    const id = queue.shift() as string;
    settled.add(id);
    const current = layer.get(id) ?? 0;
    for (const child of adjacency.downstream.get(id) ?? []) {
      layer.set(child, Math.max(layer.get(child) ?? 0, current + 1));
      const remaining = (indegree.get(child) ?? 1) - 1;
      indegree.set(child, remaining);
      if (remaining === 0) queue.push(child);
    }
    queue.sort();
  }

  // Anything left is inside a cycle: place it after its settled predecessors.
  for (const node of nodes) {
    if (settled.has(node.id)) continue;
    const parents = adjacency.upstream.get(node.id) ?? [];
    const deepestParent = parents.reduce(
      (acc, parent) => (settled.has(parent) ? Math.max(acc, layer.get(parent) ?? 0) : acc),
      -1,
    );
    layer.set(node.id, deepestParent + 1);
  }

  return layer;
}

/** Median of a numeric list, or `null` when empty. Used as the barycentre. */
function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/**
 * Layered DAG layout: x by topological depth, y by ordered index within layer.
 *
 * Within-layer ordering starts alphabetical (stable) and is refined by a fixed
 * number of median/barycentre sweeps to pull children near their parents and
 * cut edge crossings. No randomness, no iteration-until-converged.
 */
export function computeLayeredLayout(
  nodes: LineageNode[],
  edges: LineageEdge[],
  options: LayoutOptions = {},
): LayoutResult {
  const columnGap = options.columnGap ?? DEFAULT_COLUMN_GAP;
  const rowGap = options.rowGap ?? DEFAULT_ROW_GAP;

  const positions: Record<string, LayoutPosition> = {};
  if (nodes.length === 0) return { positions, layers: [], width: 0, height: 0 };

  const adjacency = buildAdjacency(nodes, edges);
  const layerOf = assignLayers(nodes, adjacency);

  const maxLayer = Math.max(...nodes.map((n) => layerOf.get(n.id) ?? 0));
  const layers: string[][] = Array.from({ length: maxLayer + 1 }, () => []);
  for (const node of [...nodes].sort((a, b) => a.id.localeCompare(b.id))) {
    layers[layerOf.get(node.id) ?? 0].push(node.id);
  }

  const orderIndex = new Map<string, number>();
  const reindex = (): void => {
    for (const layer of layers) {
      layer.forEach((id, index) => orderIndex.set(id, index));
    }
  };
  reindex();

  for (let sweep = 0; sweep < MAX_ORDERING_SWEEPS; sweep += 1) {
    // Downward sweep: order each layer by the median position of its parents.
    for (let l = 1; l < layers.length; l += 1) {
      layers[l] = sortByBarycentre(layers[l], adjacency.upstream, orderIndex);
      reindex();
    }
    // Upward sweep: order each layer by the median position of its children.
    for (let l = layers.length - 2; l >= 0; l -= 1) {
      layers[l] = sortByBarycentre(layers[l], adjacency.downstream, orderIndex);
      reindex();
    }
  }

  const tallest = layers.reduce((acc, layer) => Math.max(acc, layer.length), 0);
  const canvasHeight = Math.max(tallest, 1) * rowGap;

  layers.forEach((layer, layerIndex) => {
    // Centre each layer vertically so the graph reads as a balanced ribbon.
    const offset = (canvasHeight - layer.length * rowGap) / 2;
    layer.forEach((id, rowIndex) => {
      positions[id] = { x: layerIndex * columnGap, y: offset + rowIndex * rowGap };
    });
  });

  return {
    positions,
    layers,
    width: layers.length * columnGap,
    height: canvasHeight,
  };
}

function sortByBarycentre(
  layer: string[],
  neighbours: Map<string, string[]>,
  orderIndex: Map<string, number>,
): string[] {
  const keyed = layer.map((id, fallback) => {
    const positions = (neighbours.get(id) ?? [])
      .map((n) => orderIndex.get(n))
      .filter((v): v is number => v !== undefined);
    return { id, key: median(positions) ?? fallback };
  });

  // Stable: equal barycentres fall back to id order, so layout never jitters.
  return keyed
    .sort((a, b) => (a.key === b.key ? a.id.localeCompare(b.id) : a.key - b.key))
    .map((entry) => entry.id);
}
