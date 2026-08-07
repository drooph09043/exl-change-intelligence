import { ArrowRight, FileDiff } from 'lucide-react';

import { SeverityBadge } from '@/components/shared/SeverityBadge';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { EmptyState } from '@/components/ui/empty-state';
import { titleCase } from '@/lib/utils';
import type { SchemaChange } from '@/types/api';

export interface SchemaChangesTableProps {
  changes: SchemaChange[];
  /** Rendered when the list is empty (e.g. after filtering). */
  emptyDescription?: string;
}

/** Renders an arbitrary JSON diff value as a short, readable string. */
function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

export function SchemaChangesTable({ changes, emptyDescription }: SchemaChangesTableProps) {
  if (changes.length === 0) {
    return (
      <EmptyState
        icon={FileDiff}
        title="No changes match these filters"
        description={
          emptyDescription ??
          'Widen the severity or change-type filter to see the rest of the diff.'
        }
      />
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-700">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Change</TableHead>
            <TableHead scope="col">Severity</TableHead>
            <TableHead scope="col">Table</TableHead>
            <TableHead scope="col">Column</TableHead>
            <TableHead scope="col">Old → New</TableHead>
            <TableHead scope="col">Detail</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {changes.map((change, index) => (
            <TableRow key={`${change.table}.${change.column ?? '*'}-${change.change_type}-${index}`}>
              <TableCell className="whitespace-nowrap font-medium">
                {titleCase(change.change_type)}
                {typeof change.rename_confidence === 'number' ? (
                  <span
                    className="ml-1.5 rounded bg-slate-100 px-1 text-[10px] tabular-nums text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                    title="Confidence that this add/drop pair is really a rename"
                  >
                    {Math.round(change.rename_confidence * 100)}% rename
                  </span>
                ) : null}
              </TableCell>
              <TableCell>
                <SeverityBadge severity={change.severity} />
              </TableCell>
              <TableCell className="font-mono text-xs">{change.table}</TableCell>
              <TableCell className="font-mono text-xs">{change.column ?? '—'}</TableCell>
              <TableCell className="whitespace-nowrap font-mono text-xs">
                <span className="text-rose-700 dark:text-rose-400">
                  {formatValue(change.old_value)}
                </span>
                <ArrowRight
                  className="mx-1 inline h-3 w-3 text-slate-400"
                  aria-label="changes to"
                />
                <span className="text-emerald-700 dark:text-emerald-400">
                  {formatValue(change.new_value)}
                </span>
              </TableCell>
              <TableCell className="max-w-[28rem] text-xs text-slate-600 dark:text-slate-300">
                {change.detail}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export default SchemaChangesTable;
