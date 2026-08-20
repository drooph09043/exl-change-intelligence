import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Network } from 'lucide-react';

import {
  LineageCanvas,
  type FocusRequest,
} from '@/components/lineage/LineageCanvas';
import {
  LineageControls,
  type LineageFilterState,
} from '@/components/lineage/LineageControls';
import { NodeDetailPanel } from '@/components/lineage/NodeDetailPanel';
import { ErrorState } from '@/components/shared/ErrorState';
import { PageHeader } from '@/components/shared/PageHeader';
import { EmptyState } from '@/components/ui/empty-state';
import { Skeleton } from '@/components/ui/skeleton';
import { useLineageGraph } from '@/hooks/queries';
import type { AssetType, LineageGraph } from '@/types/api';

const EMPTY_GRAPH: LineageGraph = { nodes: [], edges: [], root_ids: [] };

const INITIAL_FILTERS: LineageFilterState = {
  assetTypes: [],
  domain: '',
  search: '',
};

export default function LineagePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { data, isPending, isError, error, refetch } = useLineageGraph();

  const [filters, setFilters] = useState<LineageFilterState>(INITIAL_FILTERS);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(
    searchParams.get('node'),
  );
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null);
  const [erViewOnly, setErViewOnly] = useState(false);


  const graph = data ?? EMPTY_GRAPH;

  const availableTypes = useMemo<AssetType[]>(() => {
    const seen = new Set<AssetType>();
    for (const node of graph.nodes) seen.add(node.asset_type);
    return [...seen].sort();
  }, [graph.nodes]);

  const availableDomains = useMemo<string[]>(() => {
    const seen = new Set<string>();
    for (const node of graph.nodes) if (node.domain) seen.add(node.domain);
    return [...seen].sort();
  }, [graph.nodes]);

  /**
   * Filtering happens client-side against the single full-graph fetch: at ~150
   * nodes it is instant, keeps the canvas from flickering on every toggle, and
   * lets the facet lists stay stable rather than collapsing to the filtered set.
   */
  const filteredGraph = useMemo<LineageGraph>(() => {
    const typeFilter = new Set(filters.assetTypes);
    const nodes = graph.nodes.filter((node) => {
      if (typeFilter.size > 0 && !typeFilter.has(node.asset_type)) return false;
      if (filters.domain && node.domain !== filters.domain) return false;
      return true;
    });
    const keep = new Set(nodes.map((n) => n.id));
    const edges = graph.edges.filter((e) => keep.has(e.source) && keep.has(e.target));
    return { nodes, edges, root_ids: graph.root_ids.filter((id) => keep.has(id)) };
  }, [graph, filters.assetTypes, filters.domain]);

  // What an ER diagram could represent, versus what this graph holds. The
  // gap between the two is the product's reason to exist, so it is worth
  // stating as a number rather than a claim.
  const erScopeCount = useMemo(
    () =>
      filteredGraph.nodes.filter((n) => ['table', 'column'].includes(String(n.asset_type)))
        .length,
    [filteredGraph.nodes],
  );

  const searchMatches = useMemo(() => {
    const term = filters.search.trim().toLowerCase();
    if (term.length < 2) return [];
    return filteredGraph.nodes.filter(
      (n) => n.name.toLowerCase().includes(term) || n.id.toLowerCase().includes(term),
    );
  }, [filteredGraph.nodes, filters.search]);

  // Keep the selected node in the URL so lineage views are shareable.
  useEffect(() => {
    const current = searchParams.get('node');
    if (current === selectedNodeId) return;
    const next = new URLSearchParams(searchParams);
    if (selectedNodeId) next.set('node', selectedNodeId);
    else next.delete('node');
    setSearchParams(next, { replace: true });
  }, [selectedNodeId, searchParams, setSearchParams]);

  const handleFocusNode = useCallback((nodeId: string) => {
    setSelectedNodeId(nodeId);
    setFocusRequest({ nodeId, nonce: Date.now() });
  }, []);

  const handleReset = useCallback(() => {
    setFilters(INITIAL_FILTERS);
    setSelectedNodeId(null);
    setFocusRequest(null);
  }, []);

  const selectionExists =
    selectedNodeId !== null && filteredGraph.nodes.some((n) => n.id === selectedNodeId);

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Data lineage"
        description="Every table, column, pipeline, API, model and dashboard in one graph. Click any asset to highlight everything downstream of it."
      />

      {isPending ? (
        <div className="space-y-4" aria-busy="true" aria-label="Loading lineage graph">
          <Skeleton className="h-24 w-full rounded-lg" />
          <Skeleton className="h-[60vh] min-h-[420px] w-full rounded-lg" />
        </div>
      ) : isError ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : graph.nodes.length === 0 ? (
        <EmptyState
          icon={Network}
          title="No lineage available"
          description="The catalog has not been loaded yet. Seed the metadata catalog and refresh to see the enterprise lineage graph."
        />
      ) : (
        <>
          <LineageControls
            filters={filters}
            onFiltersChange={setFilters}
            availableTypes={availableTypes}
            availableDomains={availableDomains}
            searchMatches={searchMatches}
            onFocusNode={handleFocusNode}
            onReset={handleReset}
            visibleCount={filteredGraph.nodes.length}
            totalCount={graph.nodes.length}
          />

          <div className="flex h-[calc(100vh-19rem)] min-h-[480px] flex-col gap-4 lg:flex-row">
            <div className="mb-2 flex flex-wrap items-center gap-3">
              <label className="flex cursor-pointer items-center gap-2 text-sm text-foreground">
                <input
                  type="checkbox"
                  checked={erViewOnly}
                  onChange={(event) => setErViewOnly(event.target.checked)}
                  className="h-4 w-4 rounded border-border"
                />
                Show only what an ER diagram covers
              </label>
              <span className="text-xs text-muted-foreground">
                {erViewOnly ? (
                  <>
                    <strong className="text-foreground">{erScopeCount}</strong> of{' '}
                    <strong className="text-foreground">{filteredGraph.nodes.length}</strong>{' '}
                    assets — an ER diagram holds tables and their foreign keys, so the
                    dashboards, models, APIs, pipelines and contracts it cannot represent are
                    greyed out.
                  </>
                ) : (
                  <>
                    An ER diagram would cover {erScopeCount} of {filteredGraph.nodes.length}{' '}
                    of these assets.
                  </>
                )}
              </span>
            </div>

            <div className="min-h-[320px] flex-1 overflow-hidden rounded-lg border border-slate-200 dark:border-slate-700">
              {filteredGraph.nodes.length === 0 ? (
                <div className="flex h-full items-center justify-center p-8">
                  <EmptyState
                    icon={Network}
                    title="No assets match these filters"
                    description="Try clearing an asset type or switching back to all domains."
                  />
                </div>
              ) : (
                <LineageCanvas
                  graph={filteredGraph}
                  selectedNodeId={selectionExists ? selectedNodeId : null}
                  onSelectNode={setSelectedNodeId}
                  searchTerm={filters.search}
                  focusRequest={focusRequest}
                  erViewOnly={erViewOnly}
                />
              )}
            </div>

            {selectionExists && selectedNodeId ? (
              <div className="w-full shrink-0 lg:h-full lg:w-[360px]">
                <NodeDetailPanel
                  nodeId={selectedNodeId}
                  graph={filteredGraph}
                  onClose={() => setSelectedNodeId(null)}
                  onSelectNode={handleFocusNode}
                />
              </div>
            ) : null}
          </div>
        </>
      )}
    </div>
  );
}
