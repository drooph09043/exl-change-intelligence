import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ChevronLeft, ChevronRight, Database } from 'lucide-react';
import { PageHeader } from '@/components/shared/PageHeader';
import { ErrorState } from '@/components/shared/ErrorState';
import { EmptyState } from '@/components/ui/empty-state';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import {
  AssetFacetFilters,
  DEFAULT_ASSET_FILTERS,
  hasActiveFilters,
  type AssetFilterState,
} from '@/components/assets/AssetFacetFilters';
import { AssetsTable } from '@/components/assets/AssetsTable';
import { AssetDetailDrawer } from '@/components/assets/AssetDetailDrawer';
import { useAssetFacets, useAssets } from '@/hooks/queries';
import type { AssetQuery } from '@/types/api';

const PAGE_SIZE = 20;
/** 236 total nodes in the graph — large enough to fetch "everything matching
 * the server-side facets" in one call when the owner facet (which the REST
 * contract does not expose as a query param) needs client-side filtering. */
const OWNER_FETCH_SIZE = 500;

export default function AssetsPage(): JSX.Element {
  const [searchParams, setSearchParams] = useSearchParams();

  const [filters, setFilters] = useState<AssetFilterState>(DEFAULT_ASSET_FILTERS);
  const [searchInput, setSearchInput] = useState('');
  const [page, setPage] = useState(1);
  const [selectedAssetId, setSelectedAssetId] = useState<string | null>(
    searchParams.get('asset'),
  );

  const facetsQuery = useAssetFacets();

  // Debounce free-text search so every keystroke doesn't fire a request.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setFilters((current) => (current.q === searchInput ? current : { ...current, q: searchInput }));
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const ownerActive = Boolean(filters.owner);

  const queryParams = useMemo<AssetQuery>(() => {
    const base: AssetQuery = {
      type: filters.type || undefined,
      criticality: filters.criticality || undefined,
      domain: filters.domain || undefined,
      q: filters.q || undefined,
    };
    if (ownerActive) {
      // The owner facet has no server-side filter param (docs/CONTRACTS.md
      // §2.7), so pull every asset matching the other facets and filter +
      // paginate client-side below.
      return { ...base, page: 1, page_size: OWNER_FETCH_SIZE };
    }
    return { ...base, page, page_size: PAGE_SIZE };
  }, [filters.type, filters.criticality, filters.domain, filters.q, ownerActive, page]);

  const assetsQuery = useAssets(queryParams);

  const allItems = assetsQuery.data?.items ?? [];
  const filteredItems = ownerActive
    ? allItems.filter((item) => item.owner === filters.owner)
    : allItems;
  const total = ownerActive ? filteredItems.length : (assetsQuery.data?.total ?? 0);
  const pageItems = ownerActive
    ? filteredItems.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)
    : filteredItems;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Keep the open asset shareable via the URL, mirroring LineagePage's `?node=`.
  useEffect(() => {
    const current = searchParams.get('asset');
    if (current === selectedAssetId) return;
    const next = new URLSearchParams(searchParams);
    if (selectedAssetId) next.set('asset', selectedAssetId);
    else next.delete('asset');
    setSearchParams(next, { replace: true });
  }, [selectedAssetId, searchParams, setSearchParams]);

  const handleFilterChange = useCallback((patch: Partial<AssetFilterState>) => {
    setFilters((current) => ({ ...current, ...patch }));
    setPage(1);
  }, []);

  const handleReset = useCallback(() => {
    setFilters(DEFAULT_ASSET_FILTERS);
    setSearchInput('');
    setPage(1);
  }, []);

  const isInitialLoading = assetsQuery.isPending && !assetsQuery.data;

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Assets"
        description="Every table, column, dashboard, model, API, pipeline, KPI and contract in the catalog — 236 assets across 8 types."
      />

      <AssetFacetFilters
        facets={facetsQuery.data}
        isLoading={facetsQuery.isPending}
        searchInput={searchInput}
        filters={filters}
        onSearchInputChange={setSearchInput}
        onFilterChange={handleFilterChange}
        onReset={handleReset}
        visibleCount={pageItems.length}
        totalCount={total}
      />

      {isInitialLoading ? (
        <Card>
          <AssetsTable items={[]} isLoading onSelect={() => undefined} />
        </Card>
      ) : assetsQuery.isError ? (
        <ErrorState error={assetsQuery.error} onRetry={() => void assetsQuery.refetch()} />
      ) : pageItems.length === 0 ? (
        <EmptyState
          icon={Database}
          title="No assets match these filters"
          description={
            hasActiveFilters(filters)
              ? 'Try clearing a filter or broadening your search.'
              : 'The asset catalog has not been loaded yet.'
          }
          action={
            hasActiveFilters(filters) ? (
              <Button variant="secondary" size="sm" onClick={handleReset}>
                Clear filters
              </Button>
            ) : undefined
          }
        />
      ) : (
        <>
          <Card className="overflow-hidden">
            <AssetsTable
              items={pageItems}
              isLoading={false}
              selectedId={selectedAssetId}
              onSelect={setSelectedAssetId}
            />
          </Card>

          <div className="flex items-center justify-between gap-3">
            <p className="text-xs text-muted-foreground">
              Page {page} of {totalPages}
            </p>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage((current) => Math.max(1, current - 1))}
              >
                <ChevronLeft aria-hidden="true" />
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
              >
                Next
                <ChevronRight aria-hidden="true" />
              </Button>
            </div>
          </div>
        </>
      )}

      <AssetDetailDrawer
        assetId={selectedAssetId}
        onOpenChange={(open) => {
          if (!open) setSelectedAssetId(null);
        }}
      />
    </div>
  );
}
