/**
 * The verdict card. This is the single thing a release manager looks at, so the
 * decision is stated in words, backed by an icon and a tint, and immediately
 * followed by the reasons that produced it.
 */

import {
  CheckCircle2,
  CircleSlash,
  PlayCircle,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  UserCheck,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Progress } from '@/components/ui/progress';
import { DECISION_META } from '@/lib/constants';
import { cn, formatPercent } from '@/lib/utils';
import type { DeploymentDecision, DeploymentGate } from '@/types/api';

const DECISION_ICON: Record<DeploymentDecision, LucideIcon> = {
  approved: ShieldCheck,
  approved_with_conditions: ShieldQuestion,
  requires_approval: UserCheck,
  rejected: ShieldAlert,
};

const DECISION_HEADLINE: Record<DeploymentDecision, string> = {
  approved: 'Safe to deploy',
  approved_with_conditions: 'Deploy only under conditions',
  requires_approval: 'Human approval required',
  rejected: 'Deployment blocked',
};

export interface DeploymentGateCardProps {
  gate: DeploymentGate | null;
  onSimulate?: () => void;
  isSimulating?: boolean;
  className?: string;
}

export function DeploymentGateCard({
  gate,
  onSimulate,
  isSimulating = false,
  className,
}: DeploymentGateCardProps): JSX.Element {
  if (!gate) {
    return (
      <Card className={className}>
        <CardContent className="flex items-center gap-3 pt-5 text-sm text-muted-foreground">
          <CircleSlash className="size-4 shrink-0" aria-hidden="true" />
          The deployment gate has not been evaluated for this report.
        </CardContent>
      </Card>
    );
  }

  const meta = DECISION_META[gate.decision];
  const Icon = DECISION_ICON[gate.decision];

  return (
    <Card className={cn('overflow-hidden', className)}>
      <div className={cn('flex flex-wrap items-center gap-3 border-b px-5 py-4', meta.bg, meta.border)}>
        <span
          className={cn(
            'flex size-10 shrink-0 items-center justify-center rounded-full bg-surface/70 ring-1 ring-inset',
            meta.text,
            meta.border,
          )}
        >
          <Icon className="size-5" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <p className={cn('text-base font-semibold leading-tight', meta.text)}>
            {DECISION_HEADLINE[gate.decision]}
          </p>
          <p className="mt-0.5 text-xs text-muted-foreground">
            Gate decision: <span className="font-medium">{meta.label}</span>
          </p>
        </div>
        {onSimulate ? (
          <Button variant="secondary" size="sm" onClick={onSimulate} isLoading={isSimulating}>
            {isSimulating ? null : <PlayCircle aria-hidden="true" />}
            Simulate deployment
          </Button>
        ) : null}
      </div>

      <CardContent className="flex flex-col gap-4 pt-4">
        <div>
          <div className="mb-1 flex items-baseline justify-between">
            <span className="text-2xs font-semibold uppercase tracking-wider text-subtle">
              Gate confidence
            </span>
            <span className="tabular text-sm font-semibold text-foreground">
              {formatPercent(gate.confidence, 1)}
            </span>
          </div>
          <Progress
            value={gate.confidence}
            size="sm"
            label="Gate confidence"
            indicatorClassName="bg-primary"
          />
        </div>

        {gate.blocking_reasons.length > 0 ? (
          <section aria-labelledby="gate-blocking-heading">
            <h4
              id="gate-blocking-heading"
              className="mb-1.5 flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-subtle"
            >
              <ShieldAlert className="size-3.5 text-risk-critical" aria-hidden="true" />
              Blocking reasons
              <Badge variant="danger" size="sm" className="tabular">
                {gate.blocking_reasons.length}
              </Badge>
            </h4>
            <ul className="flex flex-col gap-1">
              {gate.blocking_reasons.map((reason) => (
                <li
                  key={reason}
                  className="flex gap-2 rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-xs leading-relaxed text-red-900 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-100"
                >
                  <ShieldAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
                  {reason}
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {gate.conditions.length > 0 ? (
          <section aria-labelledby="gate-conditions-heading">
            <h4
              id="gate-conditions-heading"
              className="mb-1.5 flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-subtle"
            >
              <CheckCircle2 className="size-3.5 text-risk-medium" aria-hidden="true" />
              Conditions that must hold
            </h4>
            <ul className="flex flex-col gap-1">
              {gate.conditions.map((condition) => (
                <li
                  key={condition}
                  className="flex gap-2 text-xs leading-relaxed text-foreground"
                >
                  <span
                    aria-hidden="true"
                    className="mt-1.5 size-1.5 shrink-0 rounded-full bg-risk-medium"
                  />
                  {condition}
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {gate.required_approvers.length > 0 ? (
          <section aria-labelledby="gate-approvers-heading">
            <h4
              id="gate-approvers-heading"
              className="mb-1.5 flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-subtle"
            >
              <UserCheck className="size-3.5" aria-hidden="true" />
              Required approvers
            </h4>
            <div className="flex flex-wrap gap-1.5">
              {gate.required_approvers.map((approver) => (
                <Badge key={approver} variant="outline" size="sm" className="font-mono">
                  {approver}
                </Badge>
              ))}
            </div>
          </section>
        ) : null}
      </CardContent>
    </Card>
  );
}

export default DeploymentGateCard;
