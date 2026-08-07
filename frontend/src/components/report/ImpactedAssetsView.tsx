/**
 * Blast radius. The demo change touches ~36 assets across 6 asset types, so this
 * view is built to scale: aggregate first, then group by asset type, then reveal
 * rows on demand. Nothing here assumes a handful of rows.
 */

import { useMemo, useState } from 'react';
import { ChevronDown, GitBranch, Search, Target } from 'lucide-react';

import { AssetTypeBarChart } from '@/components/charts/AssetTypeBarChart';
import { RiskDonutChart } from '@/components/charts/RiskDonutChart';
import { AssetTypeIcon } from '@/components/shared/AssetTypeIcon';
import { RiskBadge } from '@/components/shared/RiskBadge';
import { RISK_FILL_CLASS } from '@/components/report/RiskFactorBars';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { Progress } from '@/components/ui/progress';
import { Select } from '@/components/ui/select';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  ASSET_TYPES,
  CRITICALITY_META,
  RISK_LABELS,
  RISK_LEVELS,
  assetTypeMeta,
} from '@/lib/constants';
import { cn, formatNumber, titleCase, truncate } from '@/lib/utils';
import type { AssetType, ImpactedAsset, RiskLevel } from '@/types/api';

const ROWS_BEFORE_COLLAPSE = 8;

export interface ImpactedAssetsViewProps {
  assets: ImpactedAsset[];
  className?: string;
}

interface AssetGroup {
  type: AssetType;
  assets: ImpactedAsset[];
  maxImpact: number;
}

export function ImpactedAssetsView({ assets, className }: ImpactedAssetsViewProps): JSX.Element {
  const [search, setSearch] = useState('');
  const [riskFilter, setRiskFilter] = useState<'all' | RiskLevel>('all');
  const [typeFilter, setTypeFilter] = useState<'all' | AssetType>('all');
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});

  const riskDistribution = useMemo(() => {
    const acc: Record<RiskLevel, number> = { low: 0, medium: 0, high: 0, critical: 0 };
    for (const asset of assets) acc[asset.risk_level] += 1;
    return acc;
  }, [assets]);

  const typeDistribution = useMemo(() => {
    const acc: Record<string, number> = {};
    for (const asset of assets) {
      const label = assetTypeMeta(asset.node.asset_type).plural;
      acc[label] = (acc[label] ?? 0) + 1;
    }
    return acc;
  }, [assets]);

  const presentTypes = useMemo(() => {
    const seen = new Set<AssetType>();
    for (const asset of assets) seen.add(asset.node.asset_type);
    return ASSET_TYPES.filter((t) => seen.has(t));
  }, [assets]);

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    return assets.filter((asset) => {
      if (riskFilter !== 'all' && asset.risk_level !== riskFilter) return false;
      if (typeFilter !== 'all' && asset.node.asset_type !== typeFilter) return false;
      if (term.length > 0) {
        const haystack = `${asset.node.name} ${asset.node.id} ${asset.node.owner ?? ''} ${
          asset.failure_mode ?? ''
        }`.toLowerCase();
        if (!haystack.includes(term)) return false;
      }
      return true;
    });
  }, [assets, search, riskFilter, typeFilter]);

  const groups = useMemo<AssetGroup[]>(() => {
    const byType = new Map<AssetType, ImpactedAsset[]>();
    for (const asset of filtered) {
      const list = byType.get(asset.node.asset_type);
      if (list) list.push(asset);
      else byType.set(asset.node.asset_type, [asset]);
    }
    return [...byType.entries()]
      .map(([type, list]) => ({
        type,
        assets: [...list].sort((a, b) => b.impact_score - a.impact_score),
        maxImpact: list.reduce((max, a) => Math.max(max, a.impact_score), 0),
      }))
      .sort((a, b) => b.maxImpact - a.maxImpact || b.assets.length - a.assets.length);
  }, [filtered]);

  const criticalCount = riskDistribution.critical + riskDistribution.high;

  if (assets.length === 0) {
    return (
      <EmptyState
        icon={Target}
        title="Nothing downstream is affected"
        description="The impact engine traced the lineage graph and found no consumers of the changed columns."
        className={className}
      />
    );
  }

  return (
    <div className={cn('flex flex-col gap-4', className)}>
      {/* Aggregate view first — the shape of the blast radius before the rows. */}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-1">
          <CardHeader>
            <CardTitle>Blast radius</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <div className="flex items-baseline gap-2">
              <span className="text-3xl font-semibold leading-none text-foreground">
                {formatNumber(assets.length)}
              </span>
              <span className="text-xs text-muted-foreground">
                downstream assets across {presentTypes.length} types
              </span>
            </div>
            <p className="text-xs leading-relaxed text-muted-foreground">
              <span className="font-semibold text-risk-critical">{formatNumber(criticalCount)}</span>{' '}
              are high or critical severity and will need owner sign-off before this change ships.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {RISK_LEVELS.map((level) =>
                riskDistribution[level] > 0 ? (
                  <span
                    key={level}
                    className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-muted px-2 py-0.5 text-2xs"
                  >
                    <span
                      aria-hidden="true"
                      className={cn('size-1.5 rounded-full', RISK_FILL_CLASS[level])}
                    />
                    {RISK_LABELS[level]}
                    <span className="tabular font-semibold">{riskDistribution[level]}</span>
                  </span>
                ) : null,
              )}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>By risk level</CardTitle>
          </CardHeader>
          <CardContent className="h-48">
            <RiskDonutChart data={riskDistribution} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>By asset type</CardTitle>
          </CardHeader>
          <CardContent className="h-48">
            <AssetTypeBarChart data={typeDistribution} />
          </CardContent>
        </Card>
      </div>

      {/* Filters. */}
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface px-3 py-2.5 shadow-card">
        <div className="relative min-w-[14rem] flex-1">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle"
            aria-hidden="true"
          />
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Filter by asset, owner or failure mode…"
            aria-label="Filter impacted assets"
            className="pl-8"
          />
        </div>
        <div className="w-44">
          <Select
            aria-label="Filter by risk level"
            value={riskFilter}
            onChange={(event) => setRiskFilter(event.target.value as 'all' | RiskLevel)}
            options={[
              { value: 'all', label: `All risk levels (${assets.length})` },
              ...RISK_LEVELS.filter((level) => riskDistribution[level] > 0).map((level) => ({
                value: level,
                label: `${RISK_LABELS[level]} (${riskDistribution[level]})`,
              })),
            ]}
          />
        </div>
        <div className="w-48">
          <Select
            aria-label="Filter by asset type"
            value={typeFilter}
            onChange={(event) => setTypeFilter(event.target.value as 'all' | AssetType)}
            options={[
              { value: 'all', label: 'All asset types' },
              ...presentTypes.map((type) => ({
                value: type,
                label: assetTypeMeta(type).plural,
              })),
            ]}
          />
        </div>
        <span className="ml-auto tabular text-2xs text-muted-foreground">
          {formatNumber(filtered.length)} of {formatNumber(assets.length)} shown
        </span>
      </div>

      {groups.length === 0 ? (
        <EmptyState
          icon={Search}
          title="No impacted assets match these filters"
          description="Clear the risk or asset-type filter to see the rest of the blast radius."
          action={
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setSearch('');
                setRiskFilter('all');
                setTypeFilter('all');
              }}
            >
              Clear filters
            </Button>
          }
        />
      ) : (
        groups.map((group) => {
          const meta = assetTypeMeta(group.type);
          const isCollapsed = collapsedGroups[group.type] ?? false;
          const showAll = expanded[group.type] ?? false;
          const visible = showAll ? group.assets : group.assets.slice(0, ROWS_BEFORE_COLLAPSE);
          const hidden = group.assets.length - visible.length;

          return (
            <section
              key={group.type}
              className="overflow-hidden rounded-lg border border-border bg-surface shadow-card"
              aria-label={`${meta.plural} impacted`}
            >
              <button
                type="button"
                onClick={() =>
                  setCollapsedGroups((prev) => ({ ...prev, [group.type]: !isCollapsed }))
                }
                aria-expanded={!isCollapsed}
                className="flex w-full items-center gap-2.5 border-b border-border bg-surface-muted/60 px-4 py-2.5 text-left transition-colors hover:bg-surface-muted"
              >
                <ChevronDown
                  className={cn(
                    'size-4 shrink-0 text-subtle transition-transform',
                    isCollapsed && '-rotate-90',
                  )}
                  aria-hidden="true"
                />
                <AssetTypeIcon type={group.type} className="size-4 shrink-0" />
                <span className="text-sm font-semibold text-foreground">{meta.plural}</span>
                <Badge variant="default" size="sm" className="tabular">
                  {group.assets.length}
                </Badge>
                <span className="ml-auto tabular text-2xs text-muted-foreground">
                  peak impact {formatNumber(group.maxImpact, 1)}
                </span>
              </button>

              {isCollapsed ? null : (
                <>
                  <Table caption={`${meta.plural} impacted by this change`}>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Asset</TableHead>
                        <TableHead className="w-24">Criticality</TableHead>
                        <TableHead className="w-16 text-right">Hops</TableHead>
                        <TableHead className="w-44">Impact</TableHead>
                        <TableHead className="w-28">Severity</TableHead>
                        <TableHead>Failure mode</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {visible.map((asset) => {
                        const crit = CRITICALITY_META[asset.node.criticality];
                        return (
                          <TableRow key={asset.node.id}>
                            <TableCell className="max-w-xs">
                              <span className="block truncate font-medium">{asset.node.name}</span>
                              <span
                                className="block truncate font-mono text-2xs text-subtle"
                                title={asset.path.join(' → ')}
                              >
                                {asset.node.owner ?? asset.node.id}
                              </span>
                            </TableCell>
                            <TableCell>
                              <span
                                className={cn(
                                  'inline-flex rounded border px-1.5 py-0.5 text-2xs font-medium',
                                  crit.bg,
                                  crit.text,
                                  crit.border,
                                )}
                                title={crit.description}
                              >
                                {crit.label}
                              </span>
                            </TableCell>
                            <TableCell className="text-right tabular text-xs text-muted-foreground">
                              {asset.depth}
                            </TableCell>
                            <TableCell>
                              <div className="flex items-center gap-2">
                                <Progress
                                  value={asset.impact_score}
                                  size="sm"
                                  className="flex-1"
                                  indicatorClassName={RISK_FILL_CLASS[asset.risk_level]}
                                  label={`${asset.node.name} impact score`}
                                />
                                <span className="w-9 shrink-0 text-right tabular text-2xs font-semibold text-foreground">
                                  {formatNumber(asset.impact_score, 0)}
                                </span>
                              </div>
                            </TableCell>
                            <TableCell>
                              <RiskBadge level={asset.risk_level} size="sm" />
                            </TableCell>
                            <TableCell className="max-w-sm">
                              <span className="block text-xs leading-relaxed text-muted-foreground">
                                {asset.failure_mode ?? '—'}
                              </span>
                              {asset.triggering_changes.length > 0 ? (
                                <span className="mt-1 flex flex-wrap gap-1">
                                  {asset.triggering_changes.slice(0, 3).map((change) => (
                                    <span
                                      key={change}
                                      className="inline-flex items-center gap-1 rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                                      title={change}
                                    >
                                      <GitBranch className="size-2.5" aria-hidden="true" />
                                      {truncate(titleCase(change), 34)}
                                    </span>
                                  ))}
                                  {asset.triggering_changes.length > 3 ? (
                                    <span className="text-[10px] text-subtle">
                                      +{asset.triggering_changes.length - 3} more
                                    </span>
                                  ) : null}
                                </span>
                              ) : null}
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>

                  {hidden > 0 || showAll ? (
                    <div className="border-t border-border px-4 py-2">
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() =>
                          setExpanded((prev) => ({ ...prev, [group.type]: !showAll }))
                        }
                      >
                        {showAll
                          ? `Show top ${ROWS_BEFORE_COLLAPSE} only`
                          : `Show all ${group.assets.length} ${meta.plural.toLowerCase()} (+${hidden})`}
                      </Button>
                    </div>
                  ) : null}
                </>
              )}
            </section>
          );
        })
      )}
    </div>
  );
}

export default ImpactedAssetsView;
