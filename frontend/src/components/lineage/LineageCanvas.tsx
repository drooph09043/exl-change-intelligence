import { useCallback, useEffect, useMemo, useRef } from 'react';
import ReactFlow, {
  Background,
  BackgroundVariant,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
  type NodeMouseHandler,
} from 'reactflow';
import 'reactflow/dist/style.css';

import { useLiveEvents } from '@/hooks/useLiveEvents';

import { ASSET_TYPE_META } from '@/lib/constants';
import { cn } from '@/lib/utils';
import type { LineageGraph } from '@/types/api';

import {
  ASSET_NODE_HEIGHT,
  ASSET_NODE_WIDTH,
  AssetNode,
  type AssetNodeData,
} from './AssetNode';
import { buildAdjacency, computeLayeredLayout, depthsFrom } from './layout';

/** Declared once at module scope — a fresh object each render remounts every node. */
const nodeTypes = { asset: AssetNode };

const EDGE_BASE = '#CBD5E1';
const EDGE_ACTIVE = '#0B3D91';

export interface FocusRequest {
  nodeId: string;
  /** Bump to re-trigger a focus on the same node. */
  nonce: number;
}

export interface LineageCanvasProps {
  graph: LineageGraph;
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string | null) => void;
  /**
   * Grey out everything an entity-relationship diagram could not represent.
   *
   * Answers the "why not just use an ER diagram?" question by showing it: an
   * ER diagram holds tables and foreign keys, so with this on, the dashboards,
   * models, APIs, pipelines and contracts fade and what remains is the whole
   * of what an ER diagram would have told you.
   */
  erViewOnly?: boolean;
  /** Highlights matching nodes with an amber ring. */
  searchTerm?: string;
  /** Pans and zooms to a node. */
  focusRequest?: FocusRequest | null;
  showMiniMap?: boolean;
  className?: string;
}

export interface LineageEdgeData {
  columns: string[];
  transformation: string | null;
}

type AssetFlowNode = Node<AssetNodeData>;
type AssetFlowEdge = Edge<LineageEdgeData>;

function LineageCanvasInner({
  graph,
  selectedNodeId,
  onSelectNode,
  erViewOnly = false,
  searchTerm = '',
  focusRequest = null,
  showMiniMap = true,
  className,
}: LineageCanvasProps) {
  const [nodes, setNodes, onNodesChange] = useNodesState<AssetNodeData>([]);

  // Blast radius of the most recent schema change, pushed over SSE. The graph
  // materialises the live baseline, so an edit never adds or removes a node --
  // it changes which of these would break.
  const { impactedNodeIds } = useLiveEvents();
  const impactedIds = useMemo(() => new Set(impactedNodeIds), [impactedNodeIds]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<LineageEdgeData>([]);
  const { fitView, setCenter } = useReactFlow();
  const lastFocusNonce = useRef<number>(-1);

  const adjacency = useMemo(
    () => buildAdjacency(graph.nodes, graph.edges),
    [graph.nodes, graph.edges],
  );

  const layout = useMemo(
    () => computeLayeredLayout(graph.nodes, graph.edges),
    [graph.nodes, graph.edges],
  );

  /** Downstream closure of the selected node, with hop counts. */
  const subtree = useMemo(() => {
    if (!selectedNodeId) return null;
    const depths = depthsFrom(selectedNodeId, adjacency.downstream);
    return { ids: new Set(depths.keys()), depths };
  }, [selectedNodeId, adjacency]);

  const matchedIds = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    if (term.length < 2) return new Set<string>();
    return new Set(
      graph.nodes
        .filter(
          (n) => n.name.toLowerCase().includes(term) || n.id.toLowerCase().includes(term),
        )
        .map((n) => n.id),
    );
  }, [graph.nodes, searchTerm]);

  // Rebuild the flow whenever the underlying graph (and therefore layout) changes.
  useEffect(() => {
    const flowNodes: AssetFlowNode[] = graph.nodes.map((node) => ({
      id: node.id,
      type: 'asset',
      position: layout.positions[node.id] ?? { x: 0, y: 0 },
      width: ASSET_NODE_WIDTH,
      height: ASSET_NODE_HEIGHT,
      draggable: true,
      data: {
        node,
        dimmed: false,
        isRoot: false,
        inSubtree: false,
        isSearchMatch: false,
        isImpacted: false,
        outsideErScope: false,
      },
    }));

    const flowEdges: AssetFlowEdge[] = graph.edges.map((edge, index) => ({
      id: `${edge.source}->${edge.target}#${index}`,
      source: edge.source,
      target: edge.target,
      type: 'smoothstep',
      label: edge.relationship && edge.relationship !== 'FEEDS' ? edge.relationship : undefined,
      labelStyle: { fontSize: 10, fill: '#64748B' },
      labelBgStyle: { fill: 'transparent' },
      style: { stroke: EDGE_BASE, strokeWidth: 1.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color: EDGE_BASE, width: 14, height: 14 },
      data: { columns: edge.columns ?? [], transformation: edge.transformation ?? null },
    }));

    setNodes(flowNodes);
    setEdges(flowEdges);
  }, [graph.nodes, graph.edges, layout, setNodes, setEdges]);

  // Patch highlight state in place so user-dragged positions survive.
  useEffect(() => {
    setNodes((current) =>
      current.map((flowNode) => {
        const inSubtree = subtree ? subtree.ids.has(flowNode.id) : false;
        const next: AssetNodeData = {
          ...flowNode.data,
          dimmed: Boolean(subtree) && !inSubtree,
          isRoot: flowNode.id === selectedNodeId,
          inSubtree,
          isSearchMatch: matchedIds.has(flowNode.id),
          isImpacted: impactedIds.has(flowNode.id),
          // Tables are the entities an ER diagram draws; columns are their
          // attributes. Everything else lives outside the database and has no
          // ER representation at all.
          outsideErScope:
            erViewOnly &&
            !['table', 'column'].includes(String(flowNode.data.node.asset_type)),
          depth: subtree ? subtree.depths.get(flowNode.id) : undefined,
        };
        return { ...flowNode, data: next, selected: flowNode.id === selectedNodeId };
      }),
    );

    setEdges((current) =>
      current.map((edge) => {
        const active = subtree ? subtree.ids.has(edge.source) && subtree.ids.has(edge.target) : false;
        const faded = Boolean(subtree) && !active;
        const stroke = active ? EDGE_ACTIVE : EDGE_BASE;
        return {
          ...edge,
          animated: active,
          style: {
            stroke,
            strokeWidth: active ? 2 : 1.5,
            opacity: faded ? 0.15 : 1,
          },
          markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: 14, height: 14 },
        };
      }),
    );
  }, [subtree, selectedNodeId, matchedIds, impactedIds, erViewOnly, setNodes, setEdges]);

  // Fit once per graph shape.
  const fitKey = `${graph.nodes.length}:${graph.edges.length}`;
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void fitView({ padding: 0.18, duration: 400, maxZoom: 1.1 });
    }, 60);
    return () => window.clearTimeout(timer);
  }, [fitKey, fitView]);

  // Search-to-focus.
  useEffect(() => {
    if (!focusRequest || focusRequest.nonce === lastFocusNonce.current) return;
    const position = layout.positions[focusRequest.nodeId];
    if (!position) return;
    lastFocusNonce.current = focusRequest.nonce;
    void setCenter(
      position.x + ASSET_NODE_WIDTH / 2,
      position.y + ASSET_NODE_HEIGHT / 2,
      { zoom: 1.25, duration: 600 },
    );
  }, [focusRequest, layout.positions, setCenter]);

  const handleNodeClick = useCallback<NodeMouseHandler>(
    (_event, node) => {
      onSelectNode(node.id === selectedNodeId ? null : node.id);
    },
    [onSelectNode, selectedNodeId],
  );

  const handlePaneClick = useCallback(() => onSelectNode(null), [onSelectNode]);

  const minimapNodeColor = useCallback((node: Node): string => {
    const data = node.data as AssetNodeData | undefined;
    if (!data) return '#CBD5E1';
    return ASSET_TYPE_META[data.node.asset_type]?.hex ?? '#CBD5E1';
  }, []);

  return (
    <div
      className={cn('h-full w-full', className)}
      role="application"
      aria-label="Data lineage graph"
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        nodeTypes={nodeTypes}
        onNodeClick={handleNodeClick}
        onPaneClick={handlePaneClick}
        nodesConnectable={false}
        elementsSelectable
        minZoom={0.08}
        maxZoom={2}
        onlyRenderVisibleElements
        className="bg-slate-50 dark:bg-slate-950"
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="#CBD5E1" />
        <Controls showInteractive={false} position="bottom-left" />
        {showMiniMap ? (
          <MiniMap
            pannable
            zoomable
            nodeColor={minimapNodeColor}
            nodeStrokeWidth={0}
            maskColor="rgba(15, 23, 42, 0.08)"
            className="!bottom-3 !right-3 !rounded-md !border !border-slate-200 dark:!border-slate-700"
          />
        ) : null}
      </ReactFlow>
    </div>
  );
}

/**
 * React Flow lineage canvas. Wrapped in its own provider so several canvases can
 * coexist (the change report embeds one alongside the main lineage page).
 */
export function LineageCanvas(props: LineageCanvasProps) {
  return (
    <ReactFlowProvider>
      <LineageCanvasInner {...props} />
    </ReactFlowProvider>
  );
}

export default LineageCanvas;
