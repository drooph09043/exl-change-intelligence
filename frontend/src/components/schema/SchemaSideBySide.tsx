import { useMemo } from 'react';
import { KeyRound, Lock, Minus, Plus, PencilLine } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import type { ColumnDefinition, TableSchema } from '@/types/api';

export type ColumnDiffStatus = 'added' | 'removed' | 'modified' | 'unchanged';

interface DiffRow {
  key: string;
  status: ColumnDiffStatus;
  before: ColumnDefinition | null;
  after: ColumnDefinition | null;
  /** Human-readable list of what changed, for modified rows. */
  deltas: string[];
}

export interface SchemaSideBySideProps {
  tableName: string;
  fromVersion: string;
  toVersion: string;
  before: TableSchema | null;
  after: TableSchema | null;
  /** Hides rows that did not change. */
  changedOnly?: boolean;
}

const STATUS_STYLE: Record<
  ColumnDiffStatus,
  { row: string; label: string; badge: string; symbol: string }
> = {
  added: {
    row: 'bg-emerald-50/70 dark:bg-emerald-950/30',
    label: 'Added',
    badge: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200',
    symbol: '+',
  },
  removed: {
    row: 'bg-rose-50/70 dark:bg-rose-950/30',
    label: 'Removed',
    badge: 'bg-rose-100 text-rose-800 dark:bg-rose-900/60 dark:text-rose-200',
    symbol: '−',
  },
  modified: {
    row: 'bg-amber-50/70 dark:bg-amber-950/30',
    label: 'Modified',
    badge: 'bg-amber-100 text-amber-900 dark:bg-amber-900/60 dark:text-amber-100',
    symbol: '~',
  },
  unchanged: {
    row: '',
    label: 'Unchanged',
    badge: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300',
    symbol: '=',
  },
};

function describeDeltas(before: ColumnDefinition, after: ColumnDefinition): string[] {
  const deltas: string[] = [];
  if (before.data_type !== after.data_type) {
    deltas.push(`type ${before.data_type} → ${after.data_type}`);
  }
  if (before.nullable !== after.nullable) {
    deltas.push(`nullable ${String(before.nullable)} → ${String(after.nullable)}`);
  }
  if (before.primary_key !== after.primary_key) {
    deltas.push(`primary key ${String(before.primary_key)} → ${String(after.primary_key)}`);
  }
  if (before.unique !== after.unique) {
    deltas.push(`unique ${String(before.unique)} → ${String(after.unique)}`);
  }
  if ((before.default ?? null) !== (after.default ?? null)) {
    deltas.push(`default ${before.default ?? 'null'} → ${after.default ?? 'null'}`);
  }
  if ((before.foreign_key ?? null) !== (after.foreign_key ?? null)) {
    deltas.push(`FK ${before.foreign_key ?? 'none'} → ${after.foreign_key ?? 'none'}`);
  }
  return deltas;
}

function buildRows(before: TableSchema | null, after: TableSchema | null): DiffRow[] {
  const beforeCols = new Map((before?.columns ?? []).map((c) => [c.name.toLowerCase(), c]));
  const afterCols = new Map((after?.columns ?? []).map((c) => [c.name.toLowerCase(), c]));

  const order: string[] = [];
  for (const c of after?.columns ?? []) order.push(c.name.toLowerCase());
  for (const c of before?.columns ?? []) {
    const key = c.name.toLowerCase();
    if (!order.includes(key)) order.push(key);
  }

  return order.map((key) => {
    const b = beforeCols.get(key) ?? null;
    const a = afterCols.get(key) ?? null;
    if (b && !a) return { key, status: 'removed', before: b, after: null, deltas: [] };
    if (!b && a) return { key, status: 'added', before: null, after: a, deltas: [] };
    if (b && a) {
      const deltas = describeDeltas(b, a);
      return {
        key,
        status: deltas.length > 0 ? 'modified' : 'unchanged',
        before: b,
        after: a,
        deltas,
      };
    }
    return { key, status: 'unchanged', before: null, after: null, deltas: [] };
  });
}

function ColumnCell({
  column,
  status,
  side,
}: {
  column: ColumnDefinition | null;
  status: ColumnDiffStatus;
  side: 'before' | 'after';
}) {
  if (!column) {
    return (
      <div className="flex h-full items-center px-3 py-2 text-xs italic text-slate-400">
        {side === 'before' ? 'not present in source' : 'not present in target'}
      </div>
    );
  }

  return (
    <div className="flex items-start gap-2 px-3 py-2">
      <span
        aria-hidden="true"
        className={cn(
          'mt-0.5 w-3 shrink-0 text-center font-mono text-xs font-bold',
          status === 'added' && 'text-emerald-600 dark:text-emerald-400',
          status === 'removed' && 'text-rose-600 dark:text-rose-400',
          status === 'modified' && 'text-amber-600 dark:text-amber-400',
          status === 'unchanged' && 'text-slate-300 dark:text-slate-600',
        )}
      >
        {STATUS_STYLE[status].symbol}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-1.5">
          <code className="font-mono text-[13px] font-medium text-slate-900 dark:text-slate-100">
            {column.name}
          </code>
          {column.primary_key ? (
            <span
              className="inline-flex items-center gap-0.5 rounded bg-slate-100 px-1 text-[10px] font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300"
              title="Primary key"
            >
              <KeyRound className="h-2.5 w-2.5" aria-hidden="true" />
              PK
            </span>
          ) : null}
          {column.pii ? (
            <span
              className="inline-flex items-center gap-0.5 rounded bg-violet-100 px-1 text-[10px] font-medium text-violet-700 dark:bg-violet-900/60 dark:text-violet-200"
              title="Contains personally identifiable information"
            >
              <Lock className="h-2.5 w-2.5" aria-hidden="true" />
              PII
            </span>
          ) : null}
        </span>
        <span className="mt-0.5 block font-mono text-[11px] text-slate-500 dark:text-slate-400">
          {column.data_type}
          {column.nullable ? '' : ' NOT NULL'}
          {column.foreign_key ? ` → ${column.foreign_key}` : ''}
        </span>
      </span>
    </div>
  );
}

/**
 * Side-by-side column view for one table across two schema versions.
 * Rows are aligned by column name so the eye tracks straight across, and status
 * is carried by a symbol + label as well as the row tint (never colour alone).
 */
export function SchemaSideBySide({
  tableName,
  fromVersion,
  toVersion,
  before,
  after,
  changedOnly = false,
}: SchemaSideBySideProps) {
  const rows = useMemo(() => buildRows(before, after), [before, after]);
  const visibleRows = changedOnly ? rows.filter((r) => r.status !== 'unchanged') : rows;

  const counts = useMemo(() => {
    const acc = { added: 0, removed: 0, modified: 0 };
    for (const row of rows) {
      if (row.status === 'added') acc.added += 1;
      if (row.status === 'removed') acc.removed += 1;
      if (row.status === 'modified') acc.modified += 1;
    }
    return acc;
  }, [rows]);

  const tableStatus: ColumnDiffStatus | 'table' =
    !before ? 'added' : !after ? 'removed' : 'table';

  return (
    <section
      className="overflow-hidden rounded-lg border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900"
      aria-label={`Schema diff for ${tableName}`}
    >
      <header className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2.5 dark:border-slate-700 dark:bg-slate-950/40">
        <h3 className="font-mono text-sm font-semibold text-slate-900 dark:text-slate-100">
          {tableName}
        </h3>
        {tableStatus === 'added' ? (
          <Badge className={STATUS_STYLE.added.badge}>New table</Badge>
        ) : null}
        {tableStatus === 'removed' ? (
          <Badge className={STATUS_STYLE.removed.badge}>Dropped table</Badge>
        ) : null}
        <span className="ml-auto flex items-center gap-2 text-xs">
          {counts.added > 0 ? (
            <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-400">
              <Plus className="h-3 w-3" aria-hidden="true" />
              {counts.added} added
            </span>
          ) : null}
          {counts.removed > 0 ? (
            <span className="inline-flex items-center gap-1 text-rose-700 dark:text-rose-400">
              <Minus className="h-3 w-3" aria-hidden="true" />
              {counts.removed} removed
            </span>
          ) : null}
          {counts.modified > 0 ? (
            <span className="inline-flex items-center gap-1 text-amber-700 dark:text-amber-400">
              <PencilLine className="h-3 w-3" aria-hidden="true" />
              {counts.modified} modified
            </span>
          ) : null}
        </span>
      </header>

      <div className="grid grid-cols-1 text-sm md:grid-cols-2">
        <div className="border-b border-slate-200 bg-slate-50/60 px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-700 dark:bg-slate-950/30 dark:text-slate-400 md:border-r">
          {fromVersion} (current)
        </div>
        <div className="hidden border-b border-slate-200 bg-slate-50/60 px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-700 dark:bg-slate-950/30 dark:text-slate-400 md:block">
          {toVersion} (proposed)
        </div>

        {visibleRows.length === 0 ? (
          <p className="col-span-full px-3 py-4 text-sm text-slate-500 dark:text-slate-400">
            No column-level changes in this table.
          </p>
        ) : (
          visibleRows.map((row) => (
            <div key={row.key} className="contents">
              <div
                className={cn(
                  'border-b border-slate-100 dark:border-slate-800 md:border-r md:border-r-slate-200 md:dark:border-r-slate-700',
                  STATUS_STYLE[row.status].row,
                )}
              >
                <ColumnCell column={row.before} status={row.status} side="before" />
              </div>
              <div
                className={cn(
                  'border-b border-slate-100 dark:border-slate-800',
                  STATUS_STYLE[row.status].row,
                )}
              >
                <ColumnCell column={row.after} status={row.status} side="after" />
                {row.deltas.length > 0 ? (
                  <p className="px-3 pb-2 pl-8 text-[11px] text-amber-800 dark:text-amber-300">
                    {row.deltas.join(' · ')}
                  </p>
                ) : null}
              </div>
            </div>
          ))
        )}
      </div>
    </section>
  );
}

export default SchemaSideBySide;
