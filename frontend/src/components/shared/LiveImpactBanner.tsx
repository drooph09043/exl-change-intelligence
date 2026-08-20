/**
 * Live readout of the most recent schema change.
 *
 * This is the visible half of the reactive loop: edit a column anywhere in the
 * app and this banner updates within a few hundred milliseconds, showing the
 * blast radius and risk score the deterministic engines just computed for the
 * edited version against the live baseline.
 *
 * The numbers here are the same ones the deployment gate uses. Nothing on this
 * banner comes from a language model.
 */

import { useLiveEvents } from '@/hooks/useLiveEvents';

const RISK_STYLES: Record<string, string> = {
  low: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/30',
  medium: 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/30',
  high: 'bg-orange-500/10 text-orange-600 dark:text-orange-400 border-orange-500/30',
  critical: 'bg-red-500/10 text-red-600 dark:text-red-400 border-red-500/30',
};

export function LiveImpactBanner(): JSX.Element | null {
  const { connected, lastEvent, impactedNodeIds, dismiss } = useLiveEvents();

  if (!lastEvent) return null;

  const riskClass = RISK_STYLES[lastEvent.risk_level ?? ''] ?? 'bg-muted text-muted-foreground border-border';

  return (
    <div
      className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-border bg-card px-4 py-3 text-sm"
      role="status"
      aria-live="polite"
    >
      <span
        className={`inline-block h-2 w-2 shrink-0 rounded-full ${
          connected ? 'bg-emerald-500' : 'bg-muted-foreground'
        }`}
        title={connected ? 'Live updates connected' : 'Reconnecting…'}
      />

      <span className="font-medium text-foreground">{lastEvent.summary}</span>

      {lastEvent.impacted_count > 0 && (
        <span className="text-muted-foreground">
          {lastEvent.impacted_count} asset{lastEvent.impacted_count === 1 ? '' : 's'} impacted
          {lastEvent.baseline ? ` vs ${lastEvent.baseline}` : ''}
        </span>
      )}

      {lastEvent.risk_score !== null && (
        <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold uppercase ${riskClass}`}>
          {lastEvent.risk_score.toFixed(1)} {lastEvent.risk_level}
        </span>
      )}

      {impactedNodeIds.length > 0 && (
        <span className="text-xs text-muted-foreground">
          highlighted on the Lineage graph
        </span>
      )}

      <button
        type="button"
        onClick={dismiss}
        className="ml-auto rounded px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
        aria-label="Dismiss this change notification"
      >
        Dismiss
      </button>
    </div>
  );
}

export default LiveImpactBanner;
