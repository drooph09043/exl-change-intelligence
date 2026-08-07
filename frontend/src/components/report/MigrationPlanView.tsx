/**
 * The expand / migrate / contract playbook. Steps are grouped by phase because
 * that is how the work is actually scheduled — expand ships now, contract ships
 * after the deprecation window closes.
 */

import { useState } from 'react';
import {
  Bell,
  CheckSquare,
  Clock,
  ListChecks,
  Route,
  RotateCcw,
  Square,
  Timer,
  TriangleAlert,
} from 'lucide-react';

import { CodeBlock } from '@/components/shared/CodeBlock';
import { Badge } from '@/components/ui/badge';
import type { BadgeProps } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Progress } from '@/components/ui/progress';
import { cn, formatNumber, titleCase } from '@/lib/utils';
import type { MigrationPlan, MigrationStep } from '@/types/api';

const PHASE_ORDER = ['expand', 'migrate', 'contract'] as const;

const PHASE_META: Record<string, { label: string; variant: BadgeProps['variant']; blurb: string }> =
  {
    expand: {
      label: 'Expand',
      variant: 'success',
      blurb: 'Additive only — old and new shapes coexist, nothing breaks yet.',
    },
    migrate: {
      label: 'Migrate',
      variant: 'warning',
      blurb: 'Backfill and cut consumers over to the new shape.',
    },
    contract: {
      label: 'Contract',
      variant: 'danger',
      blurb: 'Destructive. Only after the deprecation window closes and no reads remain.',
    },
  };

function phaseMeta(phase: string) {
  return (
    PHASE_META[phase.toLowerCase()] ?? {
      label: titleCase(phase),
      variant: 'default' as BadgeProps['variant'],
      blurb: '',
    }
  );
}

function formatDuration(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes <= 0) return '—';
  if (minutes < 60) return `${formatNumber(minutes)} min`;
  const hours = minutes / 60;
  return `${formatNumber(hours, hours % 1 === 0 ? 0 : 1)} h`;
}

export interface MigrationPlanViewProps {
  plan: MigrationPlan | null;
  className?: string;
}

function StepCard({ step }: { step: MigrationStep }): JSX.Element {
  const meta = phaseMeta(step.phase);
  return (
    <li className="relative flex gap-3 pl-1">
      <span
        aria-hidden="true"
        className="mt-1 flex size-6 shrink-0 items-center justify-center rounded-full border border-border bg-surface tabular text-2xs font-semibold text-muted-foreground"
      >
        {step.order}
      </span>
      <div className="min-w-0 flex-1 rounded-lg border border-border bg-surface p-3 shadow-card">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="text-sm font-semibold text-foreground">{step.title}</h4>
          <Badge variant={meta.variant} size="sm">
            {meta.label}
          </Badge>
          {step.reversible ? (
            <Badge variant="outline" size="sm">
              <RotateCcw aria-hidden="true" />
              Reversible
            </Badge>
          ) : (
            <Badge variant="danger" size="sm">
              <TriangleAlert aria-hidden="true" />
              Not reversible
            </Badge>
          )}
          <span className="ml-auto inline-flex items-center gap-1 tabular text-2xs text-muted-foreground">
            <Clock className="size-3" aria-hidden="true" />
            {formatDuration(step.estimated_duration_minutes)}
          </span>
        </div>

        <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{step.description}</p>

        {step.sql ? (
          <div className="mt-2.5">
            <CodeBlock code={step.sql} language="sql" filename={`step_${step.order}.sql`} />
          </div>
        ) : null}

        {step.validation ? (
          <p className="mt-2.5 flex gap-2 rounded border border-border bg-surface-muted px-2.5 py-1.5 text-2xs leading-relaxed text-muted-foreground">
            <ListChecks className="mt-px size-3.5 shrink-0" aria-hidden="true" />
            <span>
              <span className="font-semibold text-foreground">Validate: </span>
              {step.validation}
            </span>
          </p>
        ) : null}
      </div>
    </li>
  );
}

export function MigrationPlanView({ plan, className }: MigrationPlanViewProps): JSX.Element {
  const [checked, setChecked] = useState<Record<number, boolean>>({});

  if (!plan) {
    return (
      <EmptyState
        icon={Route}
        title="No migration plan generated"
        description="The migration generator has not produced a plan for this report yet. Re-run the analysis to generate one."
        className={className}
      />
    );
  }

  const knownPhases = PHASE_ORDER.filter((phase) =>
    plan.steps.some((step) => step.phase.toLowerCase() === phase),
  );
  const otherPhases = [
    ...new Set(
      plan.steps
        .map((step) => step.phase.toLowerCase())
        .filter((phase) => !PHASE_ORDER.includes(phase as (typeof PHASE_ORDER)[number])),
    ),
  ];
  const phases: string[] = [...knownPhases, ...otherPhases];
  const doneCount = Object.values(checked).filter(Boolean).length;

  return (
    <div className={cn('flex flex-col gap-4', className)}>
      <Card>
        <CardHeader className="pb-2">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="text-base">{titleCase(plan.strategy)}</CardTitle>
            {plan.requires_downtime ? (
              <Badge variant="danger" size="sm">
                <TriangleAlert aria-hidden="true" />
                Requires downtime
              </Badge>
            ) : (
              <Badge variant="success" size="sm">
                Zero-downtime
              </Badge>
            )}
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <p className="text-sm leading-relaxed text-muted-foreground">{plan.summary}</p>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-md border border-border bg-surface-muted/60 px-3 py-2">
              <dt className="text-2xs font-semibold uppercase tracking-wider text-subtle">Steps</dt>
              <dd className="tabular text-lg font-semibold text-foreground">
                {formatNumber(plan.steps.length)}
              </dd>
            </div>
            <div className="rounded-md border border-border bg-surface-muted/60 px-3 py-2">
              <dt className="text-2xs font-semibold uppercase tracking-wider text-subtle">
                Est. duration
              </dt>
              <dd className="tabular text-lg font-semibold text-foreground">
                {formatDuration(plan.estimated_duration_minutes)}
              </dd>
            </div>
            <div className="rounded-md border border-border bg-surface-muted/60 px-3 py-2">
              <dt className="text-2xs font-semibold uppercase tracking-wider text-subtle">
                Deprecation window
              </dt>
              <dd className="tabular text-lg font-semibold text-foreground">
                {formatNumber(plan.deprecation_window_days)}
                <span className="ml-1 text-xs font-normal text-muted-foreground">days</span>
              </dd>
            </div>
            <div className="rounded-md border border-border bg-surface-muted/60 px-3 py-2">
              <dt className="text-2xs font-semibold uppercase tracking-wider text-subtle">
                Owners to notify
              </dt>
              <dd className="tabular text-lg font-semibold text-foreground">
                {formatNumber(plan.notifications.length)}
              </dd>
            </div>
          </dl>
        </CardContent>
      </Card>

      {phases.map((phase) => {
        const meta = phaseMeta(phase);
        const steps = plan.steps
          .filter((step) => step.phase.toLowerCase() === phase)
          .sort((a, b) => a.order - b.order);
        if (steps.length === 0) return null;
        return (
          <section key={phase} aria-label={`${meta.label} phase`}>
            <header className="mb-2 flex flex-wrap items-baseline gap-2">
              <Badge variant={meta.variant}>{meta.label}</Badge>
              <span className="tabular text-2xs text-muted-foreground">
                {steps.length} step{steps.length === 1 ? '' : 's'}
              </span>
              {meta.blurb ? (
                <span className="text-xs text-muted-foreground">{meta.blurb}</span>
              ) : null}
            </header>
            <ol className="flex flex-col gap-2.5">
              {steps.map((step) => (
                <StepCard key={`${step.phase}-${step.order}`} step={step} />
              ))}
            </ol>
          </section>
        );
      })}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-1.5">
              <ListChecks className="size-4 text-primary dark:text-accent" aria-hidden="true" />
              Validation checklist
            </CardTitle>
            <p className="tabular text-2xs text-muted-foreground">
              {doneCount} of {plan.validation_checklist.length} confirmed · tracked in this browser
              only
            </p>
          </CardHeader>
          <CardContent className="flex flex-col gap-2">
            {plan.validation_checklist.length > 0 ? (
              <Progress
                value={
                  plan.validation_checklist.length > 0
                    ? (doneCount / plan.validation_checklist.length) * 100
                    : 0
                }
                size="sm"
                label="Validation checklist progress"
              />
            ) : null}
            {plan.validation_checklist.length === 0 ? (
              <p className="text-xs text-muted-foreground">No validation items were generated.</p>
            ) : (
              <ul className="flex flex-col gap-0.5">
                {plan.validation_checklist.map((item, index) => {
                  const isChecked = checked[index] ?? false;
                  return (
                    <li key={item}>
                      <button
                        type="button"
                        aria-pressed={isChecked}
                        onClick={() =>
                          setChecked((prev) => ({ ...prev, [index]: !isChecked }))
                        }
                        className="flex w-full items-start gap-2 rounded px-1.5 py-1.5 text-left transition-colors hover:bg-surface-muted"
                      >
                        {isChecked ? (
                          <CheckSquare
                            className="mt-px size-4 shrink-0 text-risk-low"
                            aria-hidden="true"
                          />
                        ) : (
                          <Square className="mt-px size-4 shrink-0 text-subtle" aria-hidden="true" />
                        )}
                        <span
                          className={cn(
                            'text-xs leading-relaxed',
                            isChecked
                              ? 'text-muted-foreground line-through'
                              : 'text-foreground',
                          )}
                        >
                          {item}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-1.5">
              <Bell className="size-4 text-primary dark:text-accent" aria-hidden="true" />
              Owner notifications
            </CardTitle>
            <p className="text-2xs text-muted-foreground">
              Everyone who owns something in the blast radius.
            </p>
          </CardHeader>
          <CardContent>
            {plan.notifications.length === 0 ? (
              <p className="text-xs text-muted-foreground">No owners need to be notified.</p>
            ) : (
              <ul className="flex flex-col divide-y divide-border">
                {plan.notifications.map((notification) => (
                  <li key={`${notification.owner}-${notification.channel}`} className="py-2.5 first:pt-0 last:pb-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-medium text-foreground">
                        {notification.owner}
                      </span>
                      <Badge variant="primary" size="sm">
                        {titleCase(notification.channel)}
                      </Badge>
                      <span className="ml-auto inline-flex items-center gap-1 tabular text-2xs text-muted-foreground">
                        <Timer className="size-3" aria-hidden="true" />
                        {notification.assets.length} asset
                        {notification.assets.length === 1 ? '' : 's'}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                      {notification.message}
                    </p>
                    {notification.assets.length > 0 ? (
                      <p className="mt-1 flex flex-wrap gap-1">
                        {notification.assets.slice(0, 6).map((asset) => (
                          <span
                            key={asset}
                            className="rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                          >
                            {asset}
                          </span>
                        ))}
                        {notification.assets.length > 6 ? (
                          <span className="text-[10px] text-subtle">
                            +{notification.assets.length - 6} more
                          </span>
                        ) : null}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export default MigrationPlanView;
