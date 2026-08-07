/**
 * The "how do we undo this" playbook. Rollback is the opposite mindset from
 * migration: everything here exists to answer one question fast under
 * pressure — can we still get back, and what does it cost if we do.
 */

import { Ban, CheckCircle2, Clock, ListChecks, RotateCcw, ShieldAlert, Timer } from 'lucide-react';

import { RiskBadge } from '@/components/shared/RiskBadge';
import { CodeBlock } from '@/components/shared/CodeBlock';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { cn, formatNumber } from '@/lib/utils';
import type { RollbackPlan, RollbackStep } from '@/types/api';

function formatDuration(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes <= 0) return '—';
  if (minutes < 60) return `${formatNumber(minutes)} min`;
  const hours = minutes / 60;
  return `${formatNumber(hours, hours % 1 === 0 ? 0 : 1)} h`;
}

export interface RollbackPlanViewProps {
  plan: RollbackPlan | null;
  className?: string;
}

function StepCard({ step }: { step: RollbackStep }): JSX.Element {
  return (
    <li className="relative flex gap-3 pl-1">
      <span
        aria-hidden="true"
        className="mt-1 flex size-6 shrink-0 items-center justify-center rounded-full border border-border bg-surface tabular text-2xs font-semibold text-muted-foreground"
      >
        {step.order}
      </span>
      <div className="min-w-0 flex-1 rounded-lg border border-border bg-surface p-3 shadow-card">
        <h4 className="text-sm font-semibold text-foreground">{step.title}</h4>
        <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{step.description}</p>

        {step.sql ? (
          <div className="mt-2.5">
            <CodeBlock code={step.sql} language="sql" filename={`rollback_${step.order}.sql`} />
          </div>
        ) : null}

        {step.verification ? (
          <p className="mt-2.5 flex gap-2 rounded border border-border bg-surface-muted px-2.5 py-1.5 text-2xs leading-relaxed text-muted-foreground">
            <CheckCircle2 className="mt-px size-3.5 shrink-0 text-risk-low" aria-hidden="true" />
            <span>
              <span className="font-semibold text-foreground">Verify: </span>
              {step.verification}
            </span>
          </p>
        ) : null}
      </div>
    </li>
  );
}

export function RollbackPlanView({ plan, className }: RollbackPlanViewProps): JSX.Element {
  if (!plan) {
    return (
      <EmptyState
        icon={RotateCcw}
        title="No rollback plan generated"
        description="The rollback generator has not produced a plan for this report yet. Re-run the analysis to generate one."
        className={className}
      />
    );
  }

  const orderedSteps = [...plan.steps].sort((a, b) => a.order - b.order);

  return (
    <div className={cn('flex flex-col gap-4', className)}>
      <Card className="overflow-hidden">
        <CardHeader className="pb-2">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="text-base">{plan.strategy}</CardTitle>
            <RiskBadge level={plan.data_loss_risk} size="sm" />
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <p className="text-sm leading-relaxed text-muted-foreground">{plan.summary}</p>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <div className="rounded-md border border-border bg-surface-muted/60 px-3 py-2">
              <dt className="flex items-center gap-1 text-2xs font-semibold uppercase tracking-wider text-subtle">
                <ListChecks className="size-3" aria-hidden="true" />
                Steps
              </dt>
              <dd className="tabular text-lg font-semibold text-foreground">
                {formatNumber(plan.steps.length)}
              </dd>
            </div>
            <div className="rounded-md border border-border bg-surface-muted/60 px-3 py-2">
              <dt className="flex items-center gap-1 text-2xs font-semibold uppercase tracking-wider text-subtle">
                <Clock className="size-3" aria-hidden="true" />
                Est. duration
              </dt>
              <dd className="tabular text-lg font-semibold text-foreground">
                {formatDuration(plan.estimated_duration_minutes)}
              </dd>
            </div>
            <div className="rounded-md border border-border bg-surface-muted/60 px-3 py-2">
              <dt className="flex items-center gap-1 text-2xs font-semibold uppercase tracking-wider text-subtle">
                <ShieldAlert className="size-3" aria-hidden="true" />
                Data loss risk
              </dt>
              <dd className="text-lg font-semibold text-foreground">
                {plan.data_loss_risk.charAt(0).toUpperCase() + plan.data_loss_risk.slice(1)}
              </dd>
            </div>
          </dl>
        </CardContent>
      </Card>

      {plan.point_of_no_return ? (
        <div className="flex gap-2.5 rounded-md border border-red-200 bg-red-50 px-3 py-2.5 dark:border-red-500/30 dark:bg-red-500/10">
          <Ban className="mt-0.5 size-4 shrink-0 text-red-600 dark:text-red-400" aria-hidden="true" />
          <div>
            <p className="text-2xs font-semibold uppercase tracking-wider text-red-800 dark:text-red-300">
              Point of no return
            </p>
            <p className="mt-0.5 text-xs leading-relaxed text-red-900 dark:text-red-100">
              {plan.point_of_no_return}
            </p>
          </div>
        </div>
      ) : null}

      {plan.triggers.length > 0 ? (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-1.5">
              <Timer className="size-4 text-primary dark:text-accent" aria-hidden="true" />
              When to roll back
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="flex flex-col gap-1.5">
              {plan.triggers.map((trigger) => (
                <li key={trigger} className="flex gap-2 text-xs leading-relaxed text-foreground">
                  <span
                    aria-hidden="true"
                    className="mt-1.5 size-1.5 shrink-0 rounded-full bg-risk-medium"
                  />
                  {trigger}
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      {orderedSteps.length === 0 ? (
        <p className="text-xs text-muted-foreground">No rollback steps were generated.</p>
      ) : (
        <section aria-label="Rollback steps">
          <header className="mb-2 flex flex-wrap items-baseline gap-2">
            <Badge variant="danger">
              <RotateCcw aria-hidden="true" />
              Rollback sequence
            </Badge>
            <span className="tabular text-2xs text-muted-foreground">
              {orderedSteps.length} step{orderedSteps.length === 1 ? '' : 's'}
            </span>
          </header>
          <ol className="flex flex-col gap-2.5">
            {orderedSteps.map((step) => (
              <StepCard key={step.order} step={step} />
            ))}
          </ol>
        </section>
      )}
    </div>
  );
}

export default RollbackPlanView;
