/**
 * A schema change the assistant worked out but did not make.
 *
 * This is the propose-then-apply gate. The agent can calculate exactly what a
 * column change would do -- it runs the real mutation with `dry_run` -- but it
 * has no path to performing one. Applying is this component calling the same
 * endpoint the schema editor uses, with the signed-in user's own credentials,
 * after they have seen the blast radius and pressed the button.
 *
 * Everything shown here comes from the deterministic engines. The assistant
 * chose which change to propose; it did not compute any of these numbers and
 * cannot alter them.
 */

import { useState } from 'react';

import { Button } from '@/components/ui/button';
import { useToast } from '@/components/ui/toast';
import { useAddColumn, useDropColumn, useUpdateColumn } from '@/hooks/queries';
import type { ColumnDefinition } from '@/types/api';

/** The `proposal` payload the chat endpoint returns. */
export interface ChatProposal {
  proposal: true;
  written: false;
  summary: string;
  version: string;
  table: string;
  column: string;
  action: 'add' | 'drop' | 'rename';
  new_name?: string | null;
  data_type?: string | null;
  compared_against?: string;
  impacted_count?: number;
  risk_score?: number | null;
  risk_level?: string | null;
  note?: string;
}

const RISK_STYLES: Record<string, string> = {
  low: 'text-emerald-600 dark:text-emerald-400 border-emerald-500/40 bg-emerald-500/10',
  medium: 'text-amber-600 dark:text-amber-400 border-amber-500/40 bg-amber-500/10',
  high: 'text-orange-600 dark:text-orange-400 border-orange-500/40 bg-orange-500/10',
  critical: 'text-red-600 dark:text-red-400 border-red-500/40 bg-red-500/10',
};

export function ProposalCard({ proposal }: { proposal: ChatProposal }): JSX.Element {
  const { toast } = useToast();
  const [resolved, setResolved] = useState<'applied' | 'dismissed' | null>(null);

  const addColumn = useAddColumn();
  const updateColumn = useUpdateColumn();
  const dropColumn = useDropColumn();
  const pending = addColumn.isPending || updateColumn.isPending || dropColumn.isPending;

  const apply = async (): Promise<void> => {
    const shared = {
      version: proposal.version,
      table: proposal.table,
      baseline: proposal.compared_against,
      dryRun: false,
    };
    try {
      if (proposal.action === 'drop') {
        await dropColumn.mutateAsync({ ...shared, column: proposal.column });
      } else if (proposal.action === 'rename') {
        await updateColumn.mutateAsync({
          ...shared,
          column: proposal.column,
          changes: { name: proposal.new_name ?? proposal.column },
        });
      } else {
        await addColumn.mutateAsync({
          ...shared,
          column: {
            name: proposal.column,
            data_type: proposal.data_type ?? 'TEXT',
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
      }
      toast({ variant: 'success', title: proposal.summary });
      setResolved('applied');
    } catch (error) {
      toast({
        variant: 'danger',
        title: error instanceof Error ? error.message : 'Could not apply that change.',
      });
    }
  };

  const riskClass =
    RISK_STYLES[proposal.risk_level ?? ''] ?? 'text-muted-foreground border-border bg-muted';

  return (
    <div className="mt-2 rounded-lg border-2 border-amber-500/50 bg-amber-500/5 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">
          Proposed
        </span>
        <span className="text-sm font-semibold text-foreground">{proposal.summary}</span>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        {typeof proposal.impacted_count === 'number' && (
          <span>
            {proposal.impacted_count} asset{proposal.impacted_count === 1 ? '' : 's'} impacted
            {proposal.compared_against ? ` vs ${proposal.compared_against}` : ''}
          </span>
        )}
        {proposal.risk_score !== null && proposal.risk_score !== undefined && (
          <span className={`rounded-full border px-2 py-0.5 font-semibold uppercase ${riskClass}`}>
            {proposal.risk_score.toFixed(1)} {proposal.risk_level}
          </span>
        )}
      </div>

      {resolved === null ? (
        <>
          <p className="mt-2 text-xs text-muted-foreground">
            Nothing has been written. The assistant calculated this change but cannot make
            it — applying edits the <code className="font-mono">{proposal.version}</code>{' '}
            draft under your account.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button size="sm" onClick={() => void apply()} isLoading={pending}>
              Apply
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setResolved('dismissed')}>
              Cancel
            </Button>
          </div>
        </>
      ) : (
        <p className="mt-2 text-xs font-medium text-muted-foreground">
          {resolved === 'applied' ? 'Applied.' : 'Dismissed — nothing was changed.'}
        </p>
      )}
    </div>
  );
}

export default ProposalCard;
