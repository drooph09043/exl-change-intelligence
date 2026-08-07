/**
 * Vertical execution trace of the LangGraph agent pipeline. Read top to bottom
 * like a build log: which agent ran, whether it succeeded, how long it took and
 * how many tokens it spent. The numbers here are the only place token spend is
 * surfaced in the whole app, so they get their own summary row.
 */

import type { LucideIcon } from 'lucide-react';
import { AlertCircle, Bot, CheckCircle2, CircleDashed, Clock3, Coins, Loader2, XCircle } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import type { BadgeProps } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { cn, formatDateTime, formatNumber, titleCase } from '@/lib/utils';
import type { AgentTraceEntry } from '@/types/api';

interface StatusMeta {
  label: string;
  icon: LucideIcon;
  variant: BadgeProps['variant'];
  dot: string;
}

const STATUS_META: Record<string, StatusMeta> = {
  completed: { label: 'Completed', icon: CheckCircle2, variant: 'success', dot: 'bg-risk-low' },
  success: { label: 'Completed', icon: CheckCircle2, variant: 'success', dot: 'bg-risk-low' },
  failed: { label: 'Failed', icon: XCircle, variant: 'danger', dot: 'bg-risk-critical' },
  error: { label: 'Failed', icon: XCircle, variant: 'danger', dot: 'bg-risk-critical' },
  running: { label: 'Running', icon: Loader2, variant: 'primary', dot: 'bg-primary' },
  skipped: { label: 'Skipped', icon: CircleDashed, variant: 'outline', dot: 'bg-subtle' },
  pending: { label: 'Pending', icon: CircleDashed, variant: 'outline', dot: 'bg-subtle' },
};

const FALLBACK_STATUS: StatusMeta = {
  label: 'Unknown',
  icon: AlertCircle,
  variant: 'default',
  dot: 'bg-subtle',
};

function statusMeta(status: string): StatusMeta {
  return STATUS_META[status.toLowerCase()] ?? FALLBACK_STATUS;
}

function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '—';
  if (ms < 1000) return `${formatNumber(ms)} ms`;
  return `${formatNumber(ms / 1000, 1)} s`;
}

export interface AgentTraceTimelineProps {
  entries: AgentTraceEntry[];
  className?: string;
}

export function AgentTraceTimeline({ entries, className }: AgentTraceTimelineProps): JSX.Element {
  if (entries.length === 0) {
    return (
      <EmptyState
        icon={Bot}
        title="No agent trace recorded"
        description="This report was not produced by the agent pipeline, or the trace was not captured."
        className={className}
      />
    );
  }

  const ordered = [...entries].sort(
    (a, b) => new Date(a.started_at).getTime() - new Date(b.started_at).getTime(),
  );
  const totalDuration = ordered.reduce((sum, e) => sum + (e.duration_ms ?? 0), 0);
  const totalTokens = ordered.reduce((sum, e) => sum + (e.tokens_used ?? 0), 0);
  const failedCount = ordered.filter((e) => statusMeta(e.status).variant === 'danger').length;

  return (
    <div className={cn('flex flex-col gap-4', className)}>
      <div className="flex flex-wrap items-center gap-4 rounded-lg border border-border bg-surface px-4 py-3 shadow-card">
        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Bot className="size-3.5 text-primary dark:text-accent" aria-hidden="true" />
          <span className="tabular font-semibold text-foreground">{ordered.length}</span>
          agent{ordered.length === 1 ? '' : 's'} in the pipeline
        </div>
        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Clock3 className="size-3.5" aria-hidden="true" />
          <span className="tabular font-semibold text-foreground">
            {formatDuration(totalDuration)}
          </span>
          total runtime
        </div>
        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Coins className="size-3.5" aria-hidden="true" />
          <span className="tabular font-semibold text-foreground">{formatNumber(totalTokens)}</span>
          tokens used
        </div>
        {failedCount > 0 ? (
          <Badge variant="danger" size="sm" className="ml-auto tabular">
            {failedCount} failed
          </Badge>
        ) : (
          <Badge variant="success" size="sm" className="ml-auto">
            All steps succeeded
          </Badge>
        )}
      </div>

      <ol className="relative flex flex-col gap-0" aria-label="Agent execution trace">
        {ordered.map((entry, index) => {
          const meta = statusMeta(entry.status);
          const Icon = meta.icon;
          const isLast = index === ordered.length - 1;
          return (
            <li key={`${entry.agent}-${entry.started_at}-${index}`} className="relative flex gap-3 pb-5">
              {!isLast ? (
                <span
                  aria-hidden="true"
                  className="absolute left-[11px] top-6 h-[calc(100%-0.75rem)] w-px bg-border"
                />
              ) : null}
              <span
                aria-hidden="true"
                className={cn(
                  'z-10 mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full ring-4 ring-background',
                  meta.dot,
                )}
              >
                <Icon
                  className={cn('size-3.5 text-white', entry.status.toLowerCase() === 'running' && 'animate-spin')}
                  aria-hidden="true"
                />
              </span>

              <div className="min-w-0 flex-1 rounded-lg border border-border bg-surface p-3 shadow-card">
                <div className="flex flex-wrap items-center gap-2">
                  <h4 className="font-mono text-sm font-semibold text-foreground">
                    {titleCase(entry.agent)}
                  </h4>
                  <Badge variant={meta.variant} size="sm">
                    {meta.label}
                  </Badge>
                  <span className="ml-auto inline-flex items-center gap-1 tabular text-2xs text-muted-foreground">
                    <Clock3 className="size-3" aria-hidden="true" />
                    {formatDuration(entry.duration_ms)}
                  </span>
                </div>

                <p className="mt-1 text-2xs text-subtle">{formatDateTime(entry.started_at)}</p>

                {entry.summary ? (
                  <p className="mt-2 text-xs leading-relaxed text-foreground">{entry.summary}</p>
                ) : null}

                {entry.error ? (
                  <p className="mt-2 flex gap-2 rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-2xs leading-relaxed text-red-900 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-100">
                    <XCircle className="mt-px size-3.5 shrink-0" aria-hidden="true" />
                    {entry.error}
                  </p>
                ) : null}

                {entry.tokens_used !== null ? (
                  <p className="mt-2 inline-flex items-center gap-1 rounded bg-surface-muted px-1.5 py-0.5 tabular text-2xs text-muted-foreground">
                    <Coins className="size-3" aria-hidden="true" />
                    {formatNumber(entry.tokens_used)} tokens
                  </p>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export default AgentTraceTimeline;
