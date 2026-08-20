/**
 * Compares two catalog schema versions: a filterable change table (the ground
 * truth from the deterministic diff engine) plus a per-table side-by-side view
 * for reading the actual before/after column shape.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeftRight, FileDiff, GitCompare } from 'lucide-react';

import { SchemaChangesTable } from '@/components/schema/SchemaChangesTable';
import { SchemaSideBySide } from '@/components/schema/SchemaSideBySide';
import { SchemaColumnEditor } from '@/components/schema/SchemaColumnEditor';
import { ErrorState } from '@/components/shared/ErrorState';
import { LoadingState } from '@/components/shared/LoadingState';
import { PageHeader } from '@/components/shared/PageHeader';
import { StatTile } from '@/components/shared/StatTile';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Select } from '@/components/ui/select';
import { useSchemaDiff, useSchemaVersion, useSchemaVersions } from '@/hooks/queries';
import { SEVERITIES, SEVERITY_META } from '@/lib/constants';
import { titleCase } from '@/lib/utils';
import type { BreakingSeverity, TableSchema } from '@/types/api';

const DEFAULT_FROM = 'v1';
const DEFAULT_TO = 'v2';

export default function SchemaDiffPage(): JSX.Element {
  const {
    data: versions,
    isPending: versionsPending,
    isError: versionsError,
    error: versionsErr,
    refetch: refetchVersions,
  } = useSchemaVersions();

  // The selected pair lives in the URL, not in component state. Editing a
  // draft and then reloading or switching tabs used to drop the selection back
  // to v1 -> v2, which read as "my draft reverted" -- the draft was untouched,
  // the page was just no longer looking at it.
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const fromVersion = searchParams.get('from') ?? DEFAULT_FROM;
  const toVersion = searchParams.get('to') ?? DEFAULT_TO;

  const setVersions = useCallback(
    (next: { from?: string; to?: string }) => {
      setSearchParams(
        (current) => {
          const params = new URLSearchParams(current);
          if (next.from !== undefined) params.set('from', next.from);
          if (next.to !== undefined) params.set('to', next.to);
          return params;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const setFromVersion = useCallback((v: string) => setVersions({ from: v }), [setVersions]);
  const setToVersion = useCallback((v: string) => setVersions({ to: v }), [setVersions]);
  const [severityFilter, setSeverityFilter] = useState<'all' | BreakingSeverity>('all');
  const [selectedTable, setSelectedTable] = useState<string>('');

  // Once real versions land, fall back to the first two if v1/v2 do not exist.
  useEffect(() => {
    if (!versions || versions.length === 0) return;
    const names = new Set(versions.map((v) => v.version));
    if (!names.has(fromVersion)) setFromVersion(versions[0]?.version ?? '');
    if (!names.has(toVersion)) setToVersion(versions[1]?.version ?? versions[0]?.version ?? '');
    // Only re-derive on version list changes, not on every user pick.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [versions]);

  const versionsMismatched = Boolean(fromVersion) && fromVersion === toVersion;

  const {
    data: diff,
    isPending: diffPending,
    isError: diffError,
    error: diffErr,
    refetch: refetchDiff,
  } = useSchemaDiff(fromVersion, toVersion, Boolean(fromVersion) && Boolean(toVersion) && !versionsMismatched);

  const { data: fromSchema } = useSchemaVersion(fromVersion);
  const { data: toSchema } = useSchemaVersion(toVersion);

  const filteredChanges = useMemo(() => {
    if (!diff) return [];
    if (severityFilter === 'all') return diff.changes;
    return diff.changes.filter((c) => c.severity === severityFilter);
  }, [diff, severityFilter]);

  const severityCounts = useMemo(() => {
    const acc: Record<BreakingSeverity, number> = {
      breaking: 0,
      potentially_breaking: 0,
      non_breaking: 0,
    };
    for (const change of diff?.changes ?? []) acc[change.severity] += 1;
    return acc;
  }, [diff]);

  const tableOptions = useMemo(() => {
    const names = new Set<string>();
    for (const t of fromSchema?.tables ?? []) names.add(t.name);
    for (const t of toSchema?.tables ?? []) names.add(t.name);
    for (const c of diff?.changes ?? []) names.add(c.table);
    return [...names].sort();
  }, [fromSchema, toSchema, diff]);

  // Default the side-by-side selector to the table with the most changes.
  useEffect(() => {
    if (selectedTable && tableOptions.includes(selectedTable)) return;
    if (tableOptions.length === 0) return;
    const changeCounts = new Map<string, number>();
    for (const c of diff?.changes ?? []) {
      changeCounts.set(c.table, (changeCounts.get(c.table) ?? 0) + 1);
    }
    const mostChanged = [...tableOptions].sort(
      (a, b) => (changeCounts.get(b) ?? 0) - (changeCounts.get(a) ?? 0),
    )[0];
    setSelectedTable(mostChanged ?? tableOptions[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tableOptions, diff]);

  const beforeTable: TableSchema | null =
    fromSchema?.tables.find((t) => t.name === selectedTable) ?? null;
  const afterTable: TableSchema | null =
    toSchema?.tables.find((t) => t.name === selectedTable) ?? null;

  const swapVersions = () => {
    setFromVersion(toVersion);
    setToVersion(fromVersion);
  };

  if (versionsPending) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Schema diff" description="Compare two catalog schema versions." />
        <LoadingState rows={6} />
      </div>
    );
  }

  if (versionsError) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Schema diff" description="Compare two catalog schema versions." />
        <ErrorState error={versionsErr} onRetry={() => void refetchVersions()} />
      </div>
    );
  }

  if (!versions || versions.length === 0) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Schema diff" description="Compare two catalog schema versions." />
        <EmptyState
          icon={GitCompare}
          title="No schema versions available"
          description="The catalog has not been loaded yet. Seed the metadata catalog and refresh."
        />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Schema diff"
        description="Column-level changes between two catalog schema versions, computed by the deterministic diff engine."
      />

      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="w-48">
            <label className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-subtle">
              From version
            </label>
            <Select
              aria-label="From version"
              value={fromVersion}
              onChange={(event) => setFromVersion(event.target.value)}
              options={versions.map((v) => ({
                value: v.version,
                label: `${v.version} · ${v.table_count} tables`,
              }))}
            />
          </div>

          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="mb-0.5"
            onClick={swapVersions}
            aria-label="Swap versions"
            title="Swap versions"
          >
            <ArrowLeftRight aria-hidden="true" />
          </Button>

          <div className="w-48">
            <label className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-subtle">
              To version
            </label>
            <Select
              aria-label="To version"
              value={toVersion}
              onChange={(event) => setToVersion(event.target.value)}
              options={versions.map((v) => ({
                value: v.version,
                label: `${v.version} · ${v.table_count} tables`,
              }))}
            />
          </div>

          <div className="w-52">
            <label className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-subtle">
              Severity
            </label>
            <Select
              aria-label="Filter by severity"
              value={severityFilter}
              onChange={(event) => setSeverityFilter(event.target.value as 'all' | BreakingSeverity)}
              options={[
                { value: 'all', label: `All severities (${diff?.changes.length ?? 0})` },
                ...SEVERITIES.map((severity) => ({
                  value: severity,
                  label: `${SEVERITY_META[severity].label} (${severityCounts[severity]})`,
                })),
              ]}
            />
          </div>
        </CardContent>
      </Card>

      <SchemaColumnEditor
        version={toVersion}
        baseline={fromVersion}
        onDraftCreated={setToVersion}
        onDraftDiscarded={() => setToVersion(DEFAULT_TO)}
        onRunFullReport={() =>
          navigate(`/change-report?from=${encodeURIComponent(fromVersion)}&to=${encodeURIComponent(toVersion)}`)
        }
      />

      {versionsMismatched ? (
        <EmptyState
          icon={GitCompare}
          title="Choose two different versions"
          description="Pick a distinct “from” and “to” version to compute a diff."
        />
      ) : diffPending ? (
        <LoadingState rows={6} />
      ) : diffError ? (
        <ErrorState error={diffErr} onRetry={() => void refetchDiff()} />
      ) : !diff ? (
        <EmptyState icon={GitCompare} title="No diff available" />
      ) : (
        <>
          {/* Summary counts row. */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <StatTile label="Total changes" value={diff.changes.length} icon={FileDiff} />
            {Object.entries(diff.summary_counts)
              .filter(([, count]) => count > 0)
              .sort(([, a], [, b]) => b - a)
              .map(([changeType, count]) => (
                <StatTile key={changeType} label={titleCase(changeType)} value={count} />
              ))}
          </div>

          {/* Changes table. */}
          <Card>
            <CardHeader className="pb-2">
              <CardTitle>All changes</CardTitle>
            </CardHeader>
            <CardContent>
              <SchemaChangesTable
                changes={filteredChanges}
                emptyDescription="Widen the severity filter to see the rest of the diff."
              />
            </CardContent>
          </Card>

          {/* Side-by-side, one table at a time — 12 tables is too many to render at once. */}
          <Card>
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle>Side-by-side</CardTitle>
                <div className="w-56">
                  <Select
                    aria-label="Select table to compare"
                    value={selectedTable}
                    onChange={(event) => setSelectedTable(event.target.value)}
                    options={tableOptions.map((name) => ({ value: name, label: name }))}
                  />
                </div>
              </div>
            </CardHeader>
            <CardContent>
              {selectedTable ? (
                <SchemaSideBySide
                  tableName={selectedTable}
                  fromVersion={fromVersion}
                  toVersion={toVersion}
                  before={beforeTable}
                  after={afterTable}
                />
              ) : (
                <EmptyState icon={GitCompare} title="No tables to compare" />
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
