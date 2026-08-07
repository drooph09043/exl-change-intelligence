import { Search, X } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Select, type SelectOption } from '@/components/ui/select';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { ASSET_TYPE_META, CRITICALITY_META } from '@/lib/constants';
import { titleCase } from '@/lib/utils';
import type { AssetFacets, AssetType, Criticality } from '@/types/api';

export interface AssetFilterState {
  type: string;
  criticality: string;
  domain: string;
  owner: string;
  q: string;
}

export const DEFAULT_ASSET_FILTERS: AssetFilterState = {
  type: '',
  criticality: '',
  domain: '',
  owner: '',
  q: '',
};

export function hasActiveFilters(filters: AssetFilterState): boolean {
  return Boolean(filters.type || filters.criticality || filters.domain || filters.owner || filters.q);
}

interface AssetFacetFiltersProps {
  facets: AssetFacets | undefined;
  isLoading: boolean;
  searchInput: string;
  filters: AssetFilterState;
  onSearchInputChange: (value: string) => void;
  onFilterChange: (patch: Partial<AssetFilterState>) => void;
  onReset: () => void;
  visibleCount: number;
  totalCount: number;
}

function typeLabel(value: string): string {
  return ASSET_TYPE_META[value as AssetType]?.label ?? titleCase(value);
}

function criticalityLabel(value: string): string {
  return CRITICALITY_META[value as Criticality]?.label ?? titleCase(value);
}

function toOptions(
  values: AssetFacets['types'] | undefined,
  labelFor: (value: string) => string,
): SelectOption[] {
  if (!values) return [];
  return values
    .slice()
    .sort((a, b) => b.count - a.count)
    .map((facet) => ({ value: facet.value, label: `${labelFor(facet.value)} (${facet.count})` }));
}

/**
 * Faceted search bar for the assets catalog. All four facets (type,
 * criticality, domain, owner) come from `useAssetFacets`; changing any of
 * them re-drives the paginated query in `AssetsPage`, so this component is
 * purely presentational plumbing.
 */
export function AssetFacetFilters({
  facets,
  isLoading,
  searchInput,
  filters,
  onSearchInputChange,
  onFilterChange,
  onReset,
  visibleCount,
  totalCount,
}: AssetFacetFiltersProps): JSX.Element {
  const typeOptions = toOptions(facets?.types, typeLabel);
  const criticalityOptions = toOptions(facets?.criticalities, criticalityLabel);
  const domainOptions = toOptions(facets?.domains, titleCase);
  const ownerOptions = toOptions(facets?.owners, (value) => value);

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle"
            aria-hidden="true"
          />
          <Input
            value={searchInput}
            onChange={(event) => onSearchInputChange(event.target.value)}
            placeholder="Search assets by name or id…"
            aria-label="Search assets"
            className="pl-8"
          />
        </div>
        {hasActiveFilters(filters) ? (
          <Button variant="ghost" size="sm" onClick={onReset}>
            <X aria-hidden="true" />
            Clear filters
          </Button>
        ) : null}
      </div>

      {isLoading ? (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {Array.from({ length: 4 }, (_, index) => (
            <Skeleton key={index} className="h-9 w-full" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <Select
            aria-label="Filter by asset type"
            placeholder="All types"
            value={filters.type}
            options={typeOptions}
            onChange={(event) => onFilterChange({ type: event.target.value })}
          />
          <Select
            aria-label="Filter by criticality"
            placeholder="All criticalities"
            value={filters.criticality}
            options={criticalityOptions}
            onChange={(event) => onFilterChange({ criticality: event.target.value })}
          />
          <Select
            aria-label="Filter by domain"
            placeholder="All domains"
            value={filters.domain}
            options={domainOptions}
            onChange={(event) => onFilterChange({ domain: event.target.value })}
          />
          <Select
            aria-label="Filter by owner"
            placeholder="All owners"
            value={filters.owner}
            options={ownerOptions}
            onChange={(event) => onFilterChange({ owner: event.target.value })}
          />
        </div>
      )}

      <p className="text-2xs text-subtle">
        Showing <span className="font-medium text-muted-foreground">{visibleCount}</span> of{' '}
        <span className="font-medium text-muted-foreground">{totalCount}</span> assets
      </p>
    </div>
  );
}
