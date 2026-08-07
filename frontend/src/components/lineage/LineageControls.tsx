import { useMemo, useState } from 'react';
import { Filter, RotateCcw, Search, X } from 'lucide-react';

import { AssetTypeIcon } from '@/components/shared/AssetTypeIcon';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { ASSET_TYPE_META, CRITICALITY_META } from '@/lib/constants';
import { cn } from '@/lib/utils';
import type { AssetType, Criticality, LineageNode } from '@/types/api';

export interface LineageFilterState {
  assetTypes: AssetType[];
  domain: string;
  search: string;
}

export interface LineageControlsProps {
  filters: LineageFilterState;
  onFiltersChange: (next: LineageFilterState) => void;
  /** Asset types present in the unfiltered graph. */
  availableTypes: AssetType[];
  /** Domains present in the unfiltered graph. */
  availableDomains: string[];
  /** Nodes matching the current search term, for the focus dropdown. */
  searchMatches: LineageNode[];
  onFocusNode: (nodeId: string) => void;
  onReset: () => void;
  visibleCount: number;
  totalCount: number;
}

const CRITICALITY_ORDER: Criticality[] = ['tier_1', 'tier_2', 'tier_3'];

export function LineageControls({
  filters,
  onFiltersChange,
  availableTypes,
  availableDomains,
  searchMatches,
  onFocusNode,
  onReset,
  visibleCount,
  totalCount,
}: LineageControlsProps) {
  const [showLegend, setShowLegend] = useState(false);
  const [showSuggestions, setShowSuggestions] = useState(false);

  const isFiltered =
    filters.assetTypes.length > 0 || filters.domain !== '' || filters.search !== '';

  const suggestions = useMemo(() => searchMatches.slice(0, 8), [searchMatches]);

  const toggleType = (type: AssetType): void => {
    const next = filters.assetTypes.includes(type)
      ? filters.assetTypes.filter((t) => t !== type)
      : [...filters.assetTypes, type];
    onFiltersChange({ ...filters, assetTypes: next });
  };

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3 shadow-sm dark:border-slate-700 dark:bg-slate-900">
      <div className="flex flex-wrap items-center gap-2">
        {/* Search-to-focus */}
        <div className="relative min-w-[220px] flex-1">
          <label htmlFor="lineage-search" className="sr-only">
            Search lineage nodes
          </label>
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
            aria-hidden="true"
          />
          <Input
            id="lineage-search"
            type="search"
            value={filters.search}
            placeholder="Search assets, then press Enter to focus…"
            className="pl-8"
            autoComplete="off"
            role="combobox"
            aria-expanded={showSuggestions && suggestions.length > 0}
            aria-controls="lineage-search-results"
            onChange={(event) => {
              onFiltersChange({ ...filters, search: event.target.value });
              setShowSuggestions(true);
            }}
            onFocus={() => setShowSuggestions(true)}
            onBlur={() => window.setTimeout(() => setShowSuggestions(false), 150)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && suggestions[0]) {
                event.preventDefault();
                onFocusNode(suggestions[0].id);
                setShowSuggestions(false);
              }
              if (event.key === 'Escape') setShowSuggestions(false);
            }}
          />
          {showSuggestions && filters.search.trim().length >= 2 ? (
            <ul
              id="lineage-search-results"
              role="listbox"
              aria-label="Matching assets"
              className="absolute z-30 mt-1 max-h-64 w-full overflow-y-auto rounded-md border border-slate-200 bg-white py-1 shadow-lg dark:border-slate-700 dark:bg-slate-900"
            >
              {suggestions.length === 0 ? (
                <li className="px-3 py-2 text-sm text-slate-500">No matching assets</li>
              ) : (
                suggestions.map((node) => (
                  <li key={node.id} role="option" aria-selected={false}>
                    <button
                      type="button"
                      className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-slate-100 focus:bg-slate-100 focus:outline-none dark:hover:bg-slate-800 dark:focus:bg-slate-800"
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => {
                        onFocusNode(node.id);
                        setShowSuggestions(false);
                      }}
                    >
                      <AssetTypeIcon type={node.asset_type} className="h-3.5 w-3.5 shrink-0" />
                      <span className="truncate">{node.name}</span>
                      <span className="ml-auto shrink-0 text-xs text-slate-400">
                        {ASSET_TYPE_META[node.asset_type]?.label ?? node.asset_type}
                      </span>
                    </button>
                  </li>
                ))
              )}
            </ul>
          ) : null}
        </div>

        {/* Domain filter */}
        <div className="flex items-center gap-1.5">
          <label htmlFor="lineage-domain" className="sr-only">
            Filter by domain
          </label>
          <select
            id="lineage-domain"
            value={filters.domain}
            onChange={(event) => onFiltersChange({ ...filters, domain: event.target.value })}
            className="h-9 rounded-md border border-slate-200 bg-white px-2 text-sm text-slate-700 focus:outline-none focus:ring-2 focus:ring-[#00A3E0] dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
          >
            <option value="">All domains</option>
            {availableDomains.map((domain) => (
              <option key={domain} value={domain}>
                {domain}
              </option>
            ))}
          </select>
        </div>

        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-pressed={showLegend}
          onClick={() => setShowLegend((v) => !v)}
        >
          <Filter className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
          Legend
        </Button>

        <Button type="button" variant="ghost" size="sm" onClick={onReset} disabled={!isFiltered}>
          <RotateCcw className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
          Reset
        </Button>

        <span className="ml-auto whitespace-nowrap text-xs tabular-nums text-slate-500 dark:text-slate-400">
          {visibleCount} of {totalCount} assets
        </span>
      </div>

      {/* Asset type filter chips — identity is icon + label, not colour alone. */}
      <div className="mt-2.5 flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by asset type">
        {availableTypes.map((type) => {
          const meta = ASSET_TYPE_META[type];
          const active = filters.assetTypes.includes(type);
          return (
            <button
              key={type}
              type="button"
              aria-pressed={active}
              onClick={() => toggleType(type)}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors',
                'focus:outline-none focus-visible:ring-2 focus-visible:ring-[#00A3E0] focus-visible:ring-offset-1',
                active
                  ? 'border-transparent text-white'
                  : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800',
              )}
              style={active ? { backgroundColor: meta?.hex ?? '#0B3D91' } : undefined}
            >
              <AssetTypeIcon type={type} className="h-3.5 w-3.5" />
              {meta?.label ?? type}
            </button>
          );
        })}
        {filters.assetTypes.length > 0 ? (
          <button
            type="button"
            onClick={() => onFiltersChange({ ...filters, assetTypes: [] })}
            className="inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs text-slate-500 underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#00A3E0]"
          >
            <X className="h-3 w-3" aria-hidden="true" />
            Clear types
          </button>
        ) : null}
      </div>

      {showLegend ? (
        <div className="mt-3 grid gap-3 rounded-md border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-700 dark:bg-slate-950/40 sm:grid-cols-2">
          <div>
            <p className="mb-1.5 font-semibold text-slate-700 dark:text-slate-200">Asset type</p>
            <ul className="grid grid-cols-2 gap-1.5">
              {availableTypes.map((type) => (
                <li key={type} className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
                  <span
                    className="h-2.5 w-2.5 shrink-0 rounded-sm"
                    style={{ backgroundColor: ASSET_TYPE_META[type]?.hex ?? '#94A3B8' }}
                    aria-hidden="true"
                  />
                  <AssetTypeIcon type={type} className="h-3 w-3 shrink-0" />
                  {ASSET_TYPE_META[type]?.label ?? type}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <p className="mb-1.5 font-semibold text-slate-700 dark:text-slate-200">Criticality</p>
            <ul className="space-y-1.5">
              {CRITICALITY_ORDER.map((tier) => (
                <li key={tier} className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
                  <span
                    className="h-2.5 w-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: CRITICALITY_META[tier]?.hex ?? '#94A3B8' }}
                    aria-hidden="true"
                  />
                  {CRITICALITY_META[tier]?.label ?? tier}
                </li>
              ))}
            </ul>
            <p className="mt-3 leading-relaxed text-slate-500 dark:text-slate-400">
              Click any node to highlight everything downstream of it. Everything outside
              that subtree fades. Click the canvas to clear.
            </p>
          </div>
        </div>
      ) : null}

      {isFiltered ? (
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] uppercase tracking-wide text-slate-400">Active</span>
          {filters.domain ? <Badge>domain: {filters.domain}</Badge> : null}
          {filters.search ? <Badge>search: {filters.search}</Badge> : null}
          {filters.assetTypes.map((t) => (
            <Badge key={t}>{ASSET_TYPE_META[t]?.label ?? t}</Badge>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export default LineageControls;
