import { useMemo, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowDownRight, ArrowUpRight, ExternalLink, Target, X } from 'lucide-react';

import { AssetTypeIcon } from '@/components/shared/AssetTypeIcon';
import { RiskBadge } from '@/components/shared/RiskBadge';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Separator } from '@/components/ui/separator';
import { Skeleton } from '@/components/ui/skeleton';
import { useNodeNeighbors } from '@/hooks/queries';
import { api } from '@/lib/api';
import { ASSET_TYPE_META, CRITICALITY_META } from '@/lib/constants';
import { titleCase } from '@/lib/utils';
import type { ImpactedAsset, LineageGraph, LineageNode } from '@/types/api';

export interface NodeDetailPanelProps {
  nodeId: string;
  /** The graph currently on screen, used as an instant local fallback. */
  graph: LineageGraph;
  onClose: () => void;
  onSelectNode: (nodeId: string) => void;
}

function neighboursFromGraph(
  graph: LineageGraph,
  nodeId: string,
): { upstream: LineageNode[]; downstream: LineageNode[] } {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const upstream: LineageNode[] = [];
  const downstream: LineageNode[] = [];
  for (const edge of graph.edges) {
    if (edge.target === nodeId) {
      const n = byId.get(edge.source);
      if (n && !upstream.some((u) => u.id === n.id)) upstream.push(n);
    }
    if (edge.source === nodeId) {
      const n = byId.get(edge.target);
      if (n && !downstream.some((d) => d.id === n.id)) downstream.push(n);
    }
  }
  return { upstream, downstream };
}

function NeighbourList({
  title,
  icon,
  nodes,
  emptyLabel,
  onSelectNode,
}: {
  title: string;
  icon: ReactNode;
  nodes: LineageNode[];
  emptyLabel: string;
  onSelectNode: (nodeId: string) => void;
}) {
  return (
    <section>
      <h4 className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
        {icon}
        {title}
        <span className="ml-1 rounded bg-slate-100 px-1.5 text-[10px] tabular-nums text-slate-600 dark:bg-slate-800 dark:text-slate-300">
          {nodes.length}
        </span>
      </h4>
      {nodes.length === 0 ? (
        <p className="text-sm text-slate-400">{emptyLabel}</p>
      ) : (
        <ul className="space-y-0.5">
          {nodes.map((n) => (
            <li key={n.id}>
              <button
                type="button"
                onClick={() => onSelectNode(n.id)}
                className="flex w-full items-center gap-2 rounded px-1.5 py-1 text-left text-sm text-slate-700 hover:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#00A3E0] dark:text-slate-200 dark:hover:bg-slate-800"
              >
                <AssetTypeIcon type={n.asset_type} className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{n.name}</span>
                <span className="ml-auto shrink-0 text-[11px] text-slate-400">
                  {ASSET_TYPE_META[n.asset_type]?.label ?? n.asset_type}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function NodeDetailPanel({ nodeId, graph, onClose, onSelectNode }: NodeDetailPanelProps) {
  const [impactRequested, setImpactRequested] = useState(false);
  const { data: neighbours, isLoading } = useNodeNeighbors(nodeId);

  const local = useMemo(() => neighboursFromGraph(graph, nodeId), [graph, nodeId]);
  const node = useMemo(
    () => graph.nodes.find((n) => n.id === nodeId) ?? null,
    [graph.nodes, nodeId],
  );

  const impact = useQuery({
    queryKey: ['lineage', 'impact', nodeId],
    queryFn: () => api.get<ImpactedAsset[]>(`/lineage/impact/${encodeURIComponent(nodeId)}`),
    enabled: impactRequested,
    staleTime: 60_000,
  });

  const upstream = neighbours?.upstream ?? local.upstream;
  const downstream = neighbours?.downstream ?? local.downstream;

  if (!node) {
    return null;
  }

  const typeMeta = ASSET_TYPE_META[node.asset_type];
  const criticalityMeta = CRITICALITY_META[node.criticality];
  const metadataEntries = Object.entries(node.metadata ?? {}).filter(
    ([, value]) => value !== null && value !== undefined && typeof value !== 'object',
  );

  return (
    <aside
      aria-label={`Details for ${node.name}`}
      className="flex h-full w-full flex-col overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-900"
    >
      <header
        className="flex items-start gap-3 border-b border-slate-200 p-4 dark:border-slate-700"
        style={{ borderTop: `3px solid ${typeMeta?.hex ?? '#0B3D91'}` }}
      >
        <span
          className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-md"
          style={{
            backgroundColor: `${typeMeta?.hex ?? '#0B3D91'}1A`,
            color: typeMeta?.hex ?? '#0B3D91',
          }}
          aria-hidden="true"
        >
          <AssetTypeIcon type={node.asset_type} className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-base font-semibold text-slate-900 dark:text-slate-50">
            {node.name}
          </h3>
          <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
            <span>{typeMeta?.label ?? node.asset_type}</span>
            <span aria-hidden="true">·</span>
            <span className="inline-flex items-center gap-1">
              <span
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: criticalityMeta?.hex ?? '#94A3B8' }}
                aria-hidden="true"
              />
              {criticalityMeta?.label ?? node.criticality}
            </span>
          </p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={onClose}
          aria-label="Close details panel"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </Button>
      </header>

      <div className="flex-1 overflow-y-auto p-4 text-sm">
        {node.description ? (
          <p className="mb-4 leading-relaxed text-slate-600 dark:text-slate-300">
            {node.description}
          </p>
        ) : null}

        <dl className="mb-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
          <dt className="text-slate-500 dark:text-slate-400">Node id</dt>
          <dd className="truncate font-mono text-slate-700 dark:text-slate-200" title={node.id}>
            {node.id}
          </dd>
          <dt className="text-slate-500 dark:text-slate-400">Owner</dt>
          <dd className="truncate text-slate-700 dark:text-slate-200">{node.owner ?? '—'}</dd>
          <dt className="text-slate-500 dark:text-slate-400">Domain</dt>
          <dd className="truncate text-slate-700 dark:text-slate-200">{node.domain ?? '—'}</dd>
          {metadataEntries.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="text-slate-500 dark:text-slate-400">{titleCase(key)}</dt>
              <dd className="truncate text-slate-700 dark:text-slate-200">{String(value)}</dd>
            </div>
          ))}
        </dl>

        {node.columns && node.columns.length > 0 ? (
          <>
            <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Columns ({node.columns.length})
            </h4>
            <div className="mb-4 flex flex-wrap gap-1">
              {node.columns.map((column) => (
                <span
                  key={column}
                  className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  {column}
                </span>
              ))}
            </div>
          </>
        ) : null}

        <Separator className="my-3" />

        {isLoading && upstream.length === 0 && downstream.length === 0 ? (
          <div className="space-y-2" aria-busy="true">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-6 w-full" />
            <Skeleton className="h-6 w-full" />
          </div>
        ) : (
          <div className="space-y-4">
            <NeighbourList
              title="Upstream"
              icon={<ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />}
              nodes={upstream}
              emptyLabel="No upstream dependencies — this is a source asset."
              onSelectNode={onSelectNode}
            />
            <NeighbourList
              title="Downstream"
              icon={<ArrowDownRight className="h-3.5 w-3.5" aria-hidden="true" />}
              nodes={downstream}
              emptyLabel="Nothing consumes this asset directly."
              onSelectNode={onSelectNode}
            />
          </div>
        )}

        <Separator className="my-3" />

        <section>
          <div className="mb-2 flex items-center justify-between">
            <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              <Target className="h-3.5 w-3.5" aria-hidden="true" />
              Impact analysis
            </h4>
            {!impactRequested ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setImpactRequested(true)}
              >
                Analyze impact
              </Button>
            ) : null}
          </div>

          {!impactRequested ? (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Trace every asset that would break if this node changed.
            </p>
          ) : impact.isPending ? (
            <div className="space-y-1.5" aria-busy="true">
              <Skeleton className="h-6 w-full" />
              <Skeleton className="h-6 w-5/6" />
              <Skeleton className="h-6 w-4/6" />
            </div>
          ) : impact.isError ? (
            <p className="text-xs text-red-600 dark:text-red-400">
              Could not load impact for this node.{' '}
              <button
                type="button"
                className="underline underline-offset-2"
                onClick={() => void impact.refetch()}
              >
                Retry
              </button>
            </p>
          ) : (impact.data?.length ?? 0) === 0 ? (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              No downstream assets are impacted by this node.
            </p>
          ) : (
            <ul className="space-y-1">
              {(impact.data ?? []).slice(0, 12).map((asset) => (
                <li
                  key={`${asset.node.id}-${asset.depth}`}
                  className="flex items-center gap-2 rounded border border-slate-100 px-2 py-1.5 dark:border-slate-800"
                >
                  <AssetTypeIcon type={asset.node.asset_type} className="h-3.5 w-3.5 shrink-0" />
                  <span className="min-w-0 flex-1 truncate text-xs text-slate-700 dark:text-slate-200">
                    {asset.node.name}
                  </span>
                  <Badge>depth {asset.depth}</Badge>
                  <RiskBadge level={asset.risk_level} size="sm" />
                </li>
              ))}
            </ul>
          )}
        </section>

        <Separator className="my-3" />

        <Link
          to={`/assets?q=${encodeURIComponent(node.name)}`}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#0B3D91] underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#00A3E0] dark:text-[#00A3E0]"
        >
          Open in asset catalog
          <ExternalLink className="h-3 w-3" aria-hidden="true" />
        </Link>
      </div>
    </aside>
  );
}

export default NodeDetailPanel;
