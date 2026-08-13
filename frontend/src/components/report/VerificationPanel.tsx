/**
 * The Verified Impact Engine's report tab. Two independent, LLM-free layers,
 * both against real artefacts rather than the declarative graph alone:
 *
 * - Shadow Lineage Detection (static) — parses every pipeline's SQL and every
 *   KPI's formula and diffs the columns actually touched against declared
 *   `depends_on` metadata, surfacing undeclared ("shadow") and stale edges.
 * - Executable Impact Proof (dynamic) — runs each impacted pipeline's real
 *   SQL against a sandbox database seeded from the demo CSVs, before and
 *   after the proposed change, and keeps the literal error when it breaks.
 */

import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Database,
  ShieldCheck,
  ShieldQuestion,
  XCircle,
} from 'lucide-react';

import { CodeBlock } from '@/components/shared/CodeBlock';
import { ScoreGauge } from '@/components/shared/ScoreGauge';
import { StatTile } from '@/components/shared/StatTile';
import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { cn, formatNumber } from '@/lib/utils';
import type { ExecutionProof, LineageVerification, VerificationReport } from '@/types/api';

export interface VerificationPanelProps {
  report: VerificationReport | null;
  className?: string;
}

function driftBadge(kind: string): JSX.Element {
  if (kind === 'undeclared') {
    return (
      <Badge variant="danger" size="sm">
        <ShieldQuestion aria-hidden="true" />
        Undeclared
      </Badge>
    );
  }
  return (
    <Badge variant="warning" size="sm">
      <AlertTriangle aria-hidden="true" />
      Stale
    </Badge>
  );
}

function LineageRow({ verification }: { verification: LineageVerification }): JSX.Element {
  const hasDrift = verification.shadow_dependencies.length > 0;

  return (
    <li className="rounded-lg border border-border bg-surface p-3 shadow-card">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          {verification.parsed ? (
            hasDrift ? (
              <AlertTriangle className="size-4 shrink-0 text-risk-medium" aria-hidden="true" />
            ) : (
              <CheckCircle2 className="size-4 shrink-0 text-risk-low" aria-hidden="true" />
            )
          ) : (
            <ShieldQuestion className="size-4 shrink-0 text-subtle" aria-hidden="true" />
          )}
          <span className="truncate text-sm font-semibold text-foreground">
            {verification.asset_name}
          </span>
        </div>
        <span className="tabular text-xs font-semibold text-foreground">
          {formatNumber(verification.trust_score, 0)}
          <span className="text-muted-foreground"> / 100</span>
        </span>
      </div>

      {!verification.parsed && verification.note ? (
        <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{verification.note}</p>
      ) : null}

      {hasDrift ? (
        <ul className="mt-2 flex flex-col gap-1.5">
          {verification.shadow_dependencies.map((shadow) => (
            <li
              key={`${shadow.reference}-${shadow.kind}`}
              className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-surface-muted/60 px-2.5 py-1.5"
            >
              {driftBadge(shadow.kind)}
              <code className="text-2xs font-medium text-foreground">{shadow.reference}</code>
              <span className="text-2xs text-muted-foreground">{shadow.detail}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function ProofCard({ proof }: { proof: ExecutionProof }): JSX.Element {
  const [open, setOpen] = useState(proof.breaks);

  return (
    <li className="overflow-hidden rounded-lg border border-border bg-surface shadow-card">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-3 px-3 py-2.5 text-left"
        aria-expanded={open}
      >
        <span className="flex min-w-0 items-center gap-2">
          {proof.breaks ? (
            <XCircle className="size-4 shrink-0 text-risk-critical" aria-hidden="true" />
          ) : (
            <CheckCircle2 className="size-4 shrink-0 text-risk-low" aria-hidden="true" />
          )}
          <span className="truncate text-sm font-semibold text-foreground">
            {proof.pipeline_name}
          </span>
          <Badge variant={proof.breaks ? 'danger' : 'success'} size="sm">
            {proof.breaks ? 'Breaks' : 'Unaffected'}
          </Badge>
        </span>
        <ChevronDown
          className={cn('size-4 shrink-0 text-subtle transition-transform', open && 'rotate-180')}
          aria-hidden="true"
        />
      </button>

      {open ? (
        <div className="flex flex-col gap-2.5 border-t border-border px-3 py-3">
          <p className="text-xs leading-relaxed text-foreground">{proof.proof_summary}</p>

          <div className="grid gap-2 sm:grid-cols-2">
            <div
              className={cn(
                'rounded-md border px-2.5 py-2',
                proof.baseline_status === 'success'
                  ? 'border-emerald-200 bg-emerald-50 dark:border-emerald-500/30 dark:bg-emerald-500/10'
                  : 'border-red-200 bg-red-50 dark:border-red-500/30 dark:bg-red-500/10',
              )}
            >
              <p className="text-2xs font-semibold uppercase tracking-wider text-subtle">
                Baseline
              </p>
              <p className="mt-0.5 text-xs font-medium text-foreground">
                {proof.baseline_status === 'success'
                  ? `Ran cleanly (${formatNumber(proof.baseline_row_count ?? 0)} rows)`
                  : proof.baseline_error}
              </p>
            </div>
            <div
              className={cn(
                'rounded-md border px-2.5 py-2',
                proof.post_change_status === 'success'
                  ? 'border-emerald-200 bg-emerald-50 dark:border-emerald-500/30 dark:bg-emerald-500/10'
                  : 'border-red-200 bg-red-50 dark:border-red-500/30 dark:bg-red-500/10',
              )}
            >
              <p className="text-2xs font-semibold uppercase tracking-wider text-subtle">
                After the change
              </p>
              <p className="mt-0.5 text-xs font-medium text-foreground">
                {proof.post_change_status === 'success'
                  ? `Ran cleanly (${formatNumber(proof.post_change_row_count ?? 0)} rows)`
                  : proof.post_change_error}
              </p>
            </div>
          </div>

          <CodeBlock
            code={proof.transpiled_sql}
            language="sql"
            filename={`${proof.pipeline_id}.sandbox.sql`}
          />
        </div>
      ) : null}
    </li>
  );
}

export function VerificationPanel({ report, className }: VerificationPanelProps): JSX.Element {
  const sortedLineage = useMemo(
    () =>
      report
        ? [...report.lineage_verifications].sort((a, b) => a.trust_score - b.trust_score)
        : [],
    [report],
  );
  const sortedProofs = useMemo(
    () =>
      report
        ? [...report.execution_proofs].sort((a, b) => Number(b.breaks) - Number(a.breaks))
        : [],
    [report],
  );

  if (!report) {
    return (
      <EmptyState
        icon={ShieldCheck}
        title="No verification report generated"
        description="The Verified Impact Engine has not run for this report yet. Re-run the analysis to generate one."
        className={className}
      />
    );
  }

  return (
    <div className={cn('flex flex-col gap-4', className)}>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="flex flex-col items-center justify-center p-5 lg:col-span-1">
          <ScoreGauge
            value={report.overall_trust_score}
            label="Lineage trust score"
            scale="positive"
            caption={`${formatNumber(report.lineage_verifications.length)} assets independently verified`}
          />
        </Card>
        <div className="grid grid-cols-3 gap-3 lg:col-span-2">
          <StatTile
            label="Undeclared / stale edges"
            value={report.shadow_dependency_count + report.stale_dependency_count}
            icon={ShieldQuestion}
            tone={report.shadow_dependency_count + report.stale_dependency_count > 0 ? 'danger' : 'default'}
          />
          <StatTile
            label="Confirmed breakages"
            value={report.confirmed_breakages}
            icon={XCircle}
            tone={report.confirmed_breakages > 0 ? 'danger' : 'default'}
          />
          <StatTile
            label="Pipelines proven"
            value={report.execution_proofs.length}
            icon={Database}
          />
        </div>
      </div>

      <section aria-label="Shadow lineage detection">
        <header className="mb-2 flex items-baseline gap-2">
          <h3 className="text-sm font-semibold text-foreground">Shadow lineage detection</h3>
          <span className="text-2xs text-muted-foreground">
            declared dependencies verified against real SQL / formulas
          </span>
        </header>
        {sortedLineage.length === 0 ? (
          <p className="text-xs text-muted-foreground">No assets were verified.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {sortedLineage.map((verification) => (
              <LineageRow key={verification.asset_id} verification={verification} />
            ))}
          </ul>
        )}
      </section>

      <section aria-label="Executable impact proof">
        <header className="mb-2 flex items-baseline gap-2">
          <h3 className="text-sm font-semibold text-foreground">Executable impact proof</h3>
          <span className="text-2xs text-muted-foreground">
            each impacted pipeline's real SQL, run against a sandbox before and after the change
          </span>
        </header>
        {sortedProofs.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No impacted pipeline has runnable SQL on file to prove against.
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {sortedProofs.map((proof) => (
              <ProofCard key={proof.pipeline_id} proof={proof} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

export default VerificationPanel;
