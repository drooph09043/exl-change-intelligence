/**
 * Direct-manipulation editor for a draft schema version.
 *
 * Published versions are immutable, so the first edit branches a draft. Every
 * change is previewed before it is applied: the same endpoint runs with
 * `dry_run` first, returning the exact blast radius the change would cause, and
 * nothing is written until the user confirms. That is the propose-then-apply
 * shape the chat agent will reuse in a later phase -- the editor and the agent
 * both go through this one write path, and neither can bypass the preview.
 *
 * Once applied, the server announces the change on the event stream, so the
 * lineage canvas and the impact banner update without this component telling
 * them to.
 */

import { useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '@/components/ui/button';
import { useToast } from '@/components/ui/toast';
import {
  useAddColumn,
  useCreateDraft,
  useDiscardDraft,
  useDropColumn,
  useSchemaVersion,
  useUpdateColumn,
} from '@/hooks/queries';
import type { ColumnDefinition, SchemaMutationResponse } from '@/types/api';

interface Props {
  /** Version being edited. A published name triggers the draft prompt. */
  version: string;
  /**
   * Fallback comparison target, used only when the draft has no recorded
   * parent. A draft branched from `v2` is compared against `v2`, because
   * diffing it against `v1` reports `v2`'s own changes as well as the user's --
   * 36 impacted assets before you have touched anything.
   */
  baseline: string;
  /** Called with the draft name once a draft is branched. */
  onDraftCreated?: (version: string) => void;
  /** Called after the current draft is deleted, so the page can pick a version. */
  onDraftDiscarded?: () => void;
  /** Send this pair to the full change-analysis pipeline. */
  onRunFullReport?: () => void;
}

const DRAFT_SUFFIX = '-draft';
const isDraft = (version: string): boolean => version.endsWith(DRAFT_SUFFIX);

type PendingKind = 'rename' | 'drop' | 'add';

interface Pending {
  kind: PendingKind;
  table: string;
  column: string;
  newName?: string;
  preview: SchemaMutationResponse;
}

export function SchemaColumnEditor({
  version,
  baseline,
  onDraftCreated,
  onDraftDiscarded,
  onRunFullReport,
}: Props): JSX.Element {
  const { toast } = useToast();
  const { data: schema, isLoading } = useSchemaVersion(version);

  const [table, setTable] = useState<string>('');
  const [pending, setPending] = useState<Pending | null>(null);
  const [newColumnName, setNewColumnName] = useState('');
  const [newColumnType, setNewColumnType] = useState('TEXT');
  const [renaming, setRenaming] = useState<{ column: string; value: string } | null>(null);
  const [confirmingDiscard, setConfirmingDiscard] = useState(false);

  // The confirmation step is the whole point of previewing, so it must be
  // impossible to miss. The column list scrolls inside a fixed-height box, so
  // a preview rendered after it can land below the fold -- it looked like
  // clicking Drop did nothing at all.
  const pendingRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (pending) pendingRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [pending]);

  const createDraft = useCreateDraft();
  const addColumn = useAddColumn();
  const updateColumn = useUpdateColumn();
  const dropColumn = useDropColumn();
  const discardDraft = useDiscardDraft();

  const activeTable = useMemo(() => {
    if (!schema?.tables.length) return null;
    return schema.tables.find((t) => t.name === table) ?? schema.tables[0];
  }, [schema, table]);

  // Compare against what this draft came from, so the preview and the graph
  // highlight show the user's edit rather than the gap between two releases.
  const comparisonBase = schema?.parent_version ?? baseline;

  const editable = isDraft(version);

  const handleBranch = async (): Promise<void> => {
    try {
      const draft = await createDraft.mutateAsync({ from_version: version });
      toast({ variant: 'success', title: `Draft ${draft.version} created from ${version}` });
      onDraftCreated?.(draft.version);
    } catch (error) {
      toast({ variant: 'danger', title: error instanceof Error ? error.message : 'Could not create the draft.' });
    }
  };

  const handleDiscard = async (): Promise<void> => {
    try {
      await discardDraft.mutateAsync(version);
      toast({ variant: 'success', title: `Draft ${version} discarded` });
      setConfirmingDiscard(false);
      setPending(null);
      onDraftDiscarded?.();
    } catch (error) {
      toast({
        variant: 'danger',
        title: error instanceof Error ? error.message : 'Could not discard the draft.',
      });
    }
  };

  /** Run the mutation with `dry_run` so the user sees the blast radius first. */
  const preview = async (kind: PendingKind, columnName: string, newName?: string): Promise<void> => {
    if (!activeTable) return;
    const shared = { version, table: activeTable.name, baseline: comparisonBase, dryRun: true };
    try {
      let result: SchemaMutationResponse;
      if (kind === 'add') {
        result = await addColumn.mutateAsync({
          ...shared,
          column: {
            name: columnName,
            data_type: newColumnType,
            nullable: true,
            primary_key: false,
            unique: false,
            default: null,
            foreign_key: null,
            description: null,
            pii: false,
            tags: [],
          } as ColumnDefinition,
        });
      } else if (kind === 'drop') {
        result = await dropColumn.mutateAsync({ ...shared, column: columnName });
      } else {
        result = await updateColumn.mutateAsync({
          ...shared,
          column: columnName,
          changes: { name: newName },
        });
      }
      setPending({ kind, table: activeTable.name, column: columnName, newName, preview: result });
    } catch (error) {
      toast({ variant: 'danger', title: error instanceof Error ? error.message : 'Could not preview that change.' });
    }
  };

  /** Re-run the confirmed change for real. */
  const apply = async (): Promise<void> => {
    if (!pending) return;
    const shared = { version, table: pending.table, baseline: comparisonBase, dryRun: false };
    try {
      if (pending.kind === 'add') {
        await addColumn.mutateAsync({
          ...shared,
          column: pending.preview.after as ColumnDefinition,
        });
      } else if (pending.kind === 'drop') {
        await dropColumn.mutateAsync({ ...shared, column: pending.column });
      } else {
        await updateColumn.mutateAsync({
          ...shared,
          column: pending.column,
          changes: { name: pending.newName },
        });
      }
      toast({ variant: 'success', title: pending.preview.summary });
      setPending(null);
      setRenaming(null);
      setNewColumnName('');
    } catch (error) {
      toast({ variant: 'danger', title: error instanceof Error ? error.message : 'Could not apply that change.' });
    }
  };

  if (isLoading) return <p className="text-sm text-muted-foreground">Loading schema…</p>;
  if (!schema) return <p className="text-sm text-muted-foreground">No schema loaded.</p>;

  return (
    <div className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4">
      <header className="flex flex-wrap items-center gap-3">
        <h3 className="text-sm font-semibold text-foreground">Edit columns</h3>
        <span className="rounded bg-muted px-2 py-0.5 font-mono text-xs text-muted-foreground">
          {version}
        </span>
        {!editable && (
          <>
            <span className="text-xs text-muted-foreground">
              Published versions are immutable.
            </span>
            <Button size="sm" onClick={handleBranch} disabled={createDraft.isPending}>
              {createDraft.isPending ? 'Creating…' : 'Branch a draft to edit'}
            </Button>
          </>
        )}

        {editable && !confirmingDiscard && (
          <span className="ml-auto flex items-center gap-2">
            {onRunFullReport && (
              <Button size="sm" variant="secondary" onClick={onRunFullReport}>
                Run full report
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              className="text-destructive"
              onClick={() => setConfirmingDiscard(true)}
            >
              Discard draft
            </Button>
          </span>
        )}

        {editable && confirmingDiscard && (
          <span className="ml-auto flex items-center gap-2 text-xs">
            <span className="text-muted-foreground">Delete {version} permanently?</span>
            <Button
              size="sm"
              variant="secondary"
              disabled={discardDraft.isPending}
              onClick={() => void handleDiscard()}
            >
              {discardDraft.isPending ? 'Deleting…' : 'Delete'}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirmingDiscard(false)}>
              Keep
            </Button>
          </span>
        )}
      </header>

      {pending && (
        <div
          ref={pendingRef}
          className="rounded-lg border-2 border-amber-500/60 bg-amber-500/10 p-3 shadow-sm"
        >
          <p className="text-sm font-semibold text-foreground">{pending.preview.summary}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {pending.preview.diff
              ? `${pending.preview.diff.changes.length} change(s) vs ${comparisonBase}`
              : `Compared against ${comparisonBase}`}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            Nothing has been written yet. Applying edits the draft only.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button size="sm" onClick={() => void apply()}>
              Apply
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setPending(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}

      <label className="flex items-center gap-2 text-xs text-muted-foreground">
        Table
        <select
          className="rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
          value={activeTable?.name ?? ''}
          onChange={(event) => setTable(event.target.value)}
        >
          {schema.tables.map((t) => (
            <option key={t.name} value={t.name}>
              {t.name}
            </option>
          ))}
        </select>
      </label>

      <div className="max-h-72 overflow-y-auto rounded border border-border">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-muted/60 text-xs uppercase text-muted-foreground">
            <tr>
              <th className="px-3 py-2 text-left">Column</th>
              <th className="px-3 py-2 text-left">Type</th>
              <th className="px-3 py-2 text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {activeTable?.columns.map((column) => (
              <tr key={column.name} className="border-t border-border">
                <td className="px-3 py-1.5 font-mono text-xs">
                  {renaming?.column === column.name ? (
                    <input
                      autoFocus
                      className="w-40 rounded border border-border bg-background px-2 py-1"
                      value={renaming.value}
                      onChange={(event) =>
                        setRenaming({ column: column.name, value: event.target.value })
                      }
                    />
                  ) : (
                    <>
                      {column.name}
                      {column.pii && (
                        <span className="ml-2 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-600 dark:text-amber-400">
                          pii
                        </span>
                      )}
                    </>
                  )}
                </td>
                <td className="px-3 py-1.5 font-mono text-xs text-muted-foreground">
                  {column.data_type}
                </td>
                <td className="px-3 py-1.5 text-right">
                  {renaming?.column === column.name ? (
                    <span className="flex justify-end gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={!renaming.value || renaming.value === column.name}
                        onClick={() => void preview('rename', column.name, renaming.value)}
                      >
                        Preview
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setRenaming(null)}>
                        Cancel
                      </Button>
                    </span>
                  ) : (
                    <span className="flex justify-end gap-2">
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={!editable}
                        onClick={() => setRenaming({ column: column.name, value: column.name })}
                      >
                        Rename
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={!editable}
                        onClick={() => void preview('drop', column.name)}
                      >
                        Drop
                      </Button>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="flex flex-wrap items-end gap-2">
        <input
          className="w-44 rounded border border-border bg-background px-2 py-1 text-sm"
          placeholder="new_column_name"
          value={newColumnName}
          onChange={(event) => setNewColumnName(event.target.value)}
          disabled={!editable}
        />
        <input
          className="w-28 rounded border border-border bg-background px-2 py-1 font-mono text-sm"
          value={newColumnType}
          onChange={(event) => setNewColumnType(event.target.value)}
          disabled={!editable}
        />
        <Button
          size="sm"
          disabled={!editable || !newColumnName}
          onClick={() => void preview('add', newColumnName)}
        >
          Add column
        </Button>
      </div>

    </div>
  );
}

export default SchemaColumnEditor;
