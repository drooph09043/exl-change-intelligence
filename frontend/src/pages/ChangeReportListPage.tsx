/**
 * The change report inbox: every analysis run to date, sortable and filterable,
 * plus the one-click demo action that kicks off a fresh v1 → v2 analysis.
 */

import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowDown, ArrowUp, ArrowUpDown, FileSearch, Sparkles } from 'lucide-react';

import { ErrorState } from '@/components/shared/ErrorState';
import { LoadingState } from '@/components/shared/LoadingState';
import { PageHeader } from '@/components/shared/PageHeader';
import { RiskBadge } from '@/components/shared/RiskBadge';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useAnalyzeChange, useChangeReports, useSchemaVersions } from '@/hooks/queries';
import { RISK_LABELS, RISK_LEVELS } from '@/lib/constants';
import { formatDateTime, formatNumber, titleCase } from '@/lib/utils';
import type { ChangeSummary, RiskLevel } from '@/types/api';

type SortKey = 'title' | 'risk_score' | 'breaking_changes' | 'impacted_assets' | 'status' | 'created_at';
type SortDirection = 'asc' | 'desc';

const SORTABLE_COLUMNS: Array<{ key: SortKey; label: string; className?: string }> = [
  { key: 'title', label: 'Change' },
  { key: 'risk_score', label: 'Risk' },
  { key: 'breaking_changes', label: 'Breaking' },
  { key: 'impacted_assets', label: 'Impacted' },
  { key: 'status', label: 'Status' },
  { key: 'created_at', label: 'Created' },
];

function compare(a: ChangeSummary, b: ChangeSummary, key: SortKey): number {
  switch (key) {
    case 'title':
      return a.title.localeCompare(b.title);
    case 'risk_score':
      return a.risk_score - b.risk_score;
    case 'breaking_changes':
      return a.breaking_changes - b.breaking_changes;
    case 'impacted_assets':
      return a.impacted_assets - b.impacted_assets;
    case 'status':
      return a.status.localeCompare(b.status);
    case 'created_at':
      return new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
    default:
      return 0;
  }
}

export default function ChangeReportListPage(): JSX.Element {
  const navigate = useNavigate();
  const { data: reports, isPending, isError, error, refetch } = useChangeReports();
  const analyzeChange = useAnalyzeChange();

  const [search, setSearch] = useState('');
  const [riskFilter, setRiskFilter] = useState<'all' | RiskLevel>('all');
  const [statusFilter, setStatusFilter] = useState<'all' | string>('all');
  const [sortKey, setSortKey] = useState<SortKey>('created_at');
  const [sortDirection, setSortDirection] = useState<SortDirection>('desc');

  // The pair to analyse, seeded from the query string so arriving from the
  // schema editor keeps the versions you were just looking at. Any pair the
  // catalog holds is analysable, drafts included -- the pipeline never cared
  // which two versions it was given, only the button did.
  const { data: versions = [] } = useSchemaVersions();
  const [searchParams] = useSearchParams();
  const [fromVersion, setFromVersion] = useState(searchParams.get('from') ?? 'v1');
  const [toVersion, setToVersion] = useState(searchParams.get('to') ?? 'v2');

  useEffect(() => {
    if (!versions.length) return;
    const names = new Set(versions.map((v) => v.version));
    if (!names.has(fromVersion)) setFromVersion(versions[0]?.version ?? 'v1');
    if (!names.has(toVersion)) setToVersion(versions[1]?.version ?? versions[0]?.version ?? 'v2');
  }, [versions, fromVersion, toVersion]);

  const versionOptions = useMemo(
    () => versions.map((v) => ({ value: v.version, label: v.version })),
    [versions],
  );
  const sameVersion = fromVersion === toVersion;

  const statusOptions = useMemo(() => {
    const seen = new Set<string>();
    for (const report of reports ?? []) seen.add(report.status);
    return [...seen].sort();
  }, [reports]);

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    return (reports ?? []).filter((report) => {
      if (riskFilter !== 'all' && report.risk_level !== riskFilter) return false;
      if (statusFilter !== 'all' && report.status !== statusFilter) return false;
      if (term.length > 0) {
        const haystack = `${report.title} ${report.report_id} ${report.author ?? ''} ${report.from_version} ${report.to_version}`.toLowerCase();
        if (!haystack.includes(term)) return false;
      }
      return true;
    });
  }, [reports, search, riskFilter, statusFilter]);

  const sorted = useMemo(() => {
    const copy = [...filtered];
    copy.sort((a, b) => compare(a, b, sortKey) * (sortDirection === 'asc' ? 1 : -1));
    return copy;
  }, [filtered, sortKey, sortDirection]);

  const toggleSort = (key: SortKey) => {
    if (key === sortKey) {
      setSortDirection((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setSortDirection(key === 'created_at' ? 'desc' : 'asc');
    }
  };

  const handleAnalyze = () => {
    if (sameVersion) return;
    analyzeChange.mutate(
      {
        from_version: fromVersion,
        to_version: toVersion,
        title: `${fromVersion} → ${toVersion} schema change`,
      },
      {
        onSuccess: (report) => {
          navigate(`/change-report/${report.report_id}`);
        },
      },
    );
  };

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Change reports"
        description="Every schema change analysis run through the risk, impact and gate engines."
        actions={
          <div className="flex flex-wrap items-end gap-2">
            <label className="flex flex-col gap-1">
              <span className="text-2xs font-semibold uppercase tracking-wider text-subtle">
                From
              </span>
              <Select
                aria-label="Baseline version to analyse from"
                value={fromVersion}
                onChange={(event) => setFromVersion(event.target.value)}
                options={versionOptions}
                className="w-36"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-2xs font-semibold uppercase tracking-wider text-subtle">
                To
              </span>
              <Select
                aria-label="Proposed version to analyse"
                value={toVersion}
                onChange={(event) => setToVersion(event.target.value)}
                options={versionOptions}
                className="w-36"
              />
            </label>
            <Button
              onClick={handleAnalyze}
              isLoading={analyzeChange.isPending}
              disabled={sameVersion || !versions.length}
              title={sameVersion ? 'Pick two different versions' : undefined}
            >
              {analyzeChange.isPending ? null : <Sparkles aria-hidden="true" />}
              Analyze {fromVersion} → {toVersion}
            </Button>
          </div>
        }
      />

      {analyzeChange.isError ? (
        <ErrorState
          error={analyzeChange.error}
          title="Could not run the analysis"
          onRetry={handleAnalyze}
        />
      ) : null}

      {isPending ? (
        <LoadingState rows={6} />
      ) : isError ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : !reports || reports.length === 0 ? (
        <EmptyState
          icon={FileSearch}
          title="No change reports yet"
          description="Run your first analysis to see risk, impact and deployment gate results here."
          action={
            <Button onClick={handleAnalyze} isLoading={analyzeChange.isPending}>
              Analyze v1 → v2
            </Button>
          }
        />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface px-3 py-2.5 shadow-card">
            <div className="min-w-[14rem] flex-1">
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search by title, author or version…"
                aria-label="Search change reports"
              />
            </div>
            <div className="w-44">
              <Select
                aria-label="Filter by risk level"
                value={riskFilter}
                onChange={(event) => setRiskFilter(event.target.value as 'all' | RiskLevel)}
                options={[
                  { value: 'all', label: `All risk levels (${reports.length})` },
                  ...RISK_LEVELS.map((level) => ({
                    value: level,
                    label: RISK_LABELS[level],
                  })),
                ]}
              />
            </div>
            <div className="w-44">
              <Select
                aria-label="Filter by status"
                value={statusFilter}
                onChange={(event) => setStatusFilter(event.target.value)}
                options={[
                  { value: 'all', label: 'All statuses' },
                  ...statusOptions.map((status) => ({ value: status, label: titleCase(status) })),
                ]}
              />
            </div>
            <span className="ml-auto tabular text-2xs text-muted-foreground">
              {formatNumber(sorted.length)} of {formatNumber(reports.length)} shown
            </span>
          </div>

          {sorted.length === 0 ? (
            <EmptyState
              icon={FileSearch}
              title="No reports match these filters"
              description="Clear the search, risk or status filter to see the rest of the list."
              action={
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    setSearch('');
                    setRiskFilter('all');
                    setStatusFilter('all');
                  }}
                >
                  Clear filters
                </Button>
              }
            />
          ) : (
            <div className="overflow-hidden rounded-lg border border-border bg-surface shadow-card">
              <Table caption="Change reports">
                <TableHeader>
                  <TableRow>
                    {SORTABLE_COLUMNS.map((column) => (
                      <TableHead key={column.key} className={column.className}>
                        <button
                          type="button"
                          onClick={() => toggleSort(column.key)}
                          className="inline-flex items-center gap-1 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          {column.label}
                          {sortKey === column.key ? (
                            sortDirection === 'asc' ? (
                              <ArrowUp className="size-3" aria-hidden="true" />
                            ) : (
                              <ArrowDown className="size-3" aria-hidden="true" />
                            )
                          ) : (
                            <ArrowUpDown className="size-3 opacity-40" aria-hidden="true" />
                          )}
                        </button>
                      </TableHead>
                    ))}
                    <TableHead className="w-16" />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {sorted.map((report) => (
                    <TableRow
                      key={report.report_id}
                      interactive
                      onClick={() => navigate(`/change-report/${report.report_id}`)}
                    >
                      <TableCell className="max-w-sm">
                        <Link
                          to={`/change-report/${report.report_id}`}
                          onClick={(event) => event.stopPropagation()}
                          className="block truncate font-medium text-foreground hover:underline"
                        >
                          {report.title}
                        </Link>
                        <span className="block truncate font-mono text-2xs text-subtle">
                          {report.from_version} → {report.to_version}
                          {report.author ? ` · ${report.author}` : ''}
                        </span>
                      </TableCell>
                      <TableCell>
                        <RiskBadge level={report.risk_level} score={report.risk_score} size="sm" />
                      </TableCell>
                      <TableCell className="tabular">
                        {formatNumber(report.breaking_changes)}
                      </TableCell>
                      <TableCell className="tabular">
                        {formatNumber(report.impacted_assets)}
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline" size="sm">
                          {titleCase(report.status)}
                        </Badge>
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-xs text-muted-foreground">
                        {formatDateTime(report.created_at)}
                      </TableCell>
                      <TableCell />
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
