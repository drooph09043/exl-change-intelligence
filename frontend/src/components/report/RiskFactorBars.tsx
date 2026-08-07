/**
 * Risk factor breakdown — how the headline score was actually composed.
 *
 * Two reads on the same data: a stacked composition bar (what fraction of the
 * score each factor contributed) and a per-factor row carrying the raw value,
 * the normalised 0–1 signal and the weight that turned it into points.
 */

import { useMemo } from 'react';
import { Scale } from 'lucide-react';

import { Progress } from '@/components/ui/progress';
import { EmptyState } from '@/components/ui/empty-state';
import { CHART_COLORS, riskLevelFromScore } from '@/lib/constants';
import { cn, formatNumber, formatPercent, titleCase } from '@/lib/utils';
import type { RiskFactor, RiskLevel } from '@/types/api';

/** Static class map — Tailwind cannot see dynamically built class names. */
export const RISK_FILL_CLASS: Record<RiskLevel, string> = {
  low: 'bg-risk-low',
  medium: 'bg-risk-medium',
  high: 'bg-risk-high',
  critical: 'bg-risk-critical',
};

export const RISK_TEXT_CLASS: Record<RiskLevel, string> = {
  low: 'text-risk-low',
  medium: 'text-risk-medium',
  high: 'text-risk-high',
  critical: 'text-risk-critical',
};

export interface RiskFactorBarsProps {
  factors: RiskFactor[];
  /** Headline score, used to label the composition bar. */
  score?: number;
  className?: string;
}

export function RiskFactorBars({ factors, score, className }: RiskFactorBarsProps): JSX.Element {
  const ordered = useMemo(
    () => [...factors].sort((a, b) => b.contribution - a.contribution),
    [factors],
  );

  const totalContribution = useMemo(
    () => ordered.reduce((sum, f) => sum + Math.max(0, f.contribution), 0),
    [ordered],
  );

  if (ordered.length === 0) {
    return (
      <EmptyState
        icon={Scale}
        title="No factor breakdown"
        description="The risk engine did not return a weighted factor decomposition for this change."
      />
    );
  }

  return (
    <div className={cn('flex flex-col gap-4', className)}>
      {/* Composition — one bar, segments in fixed palette order. */}
      <div>
        <div className="mb-1.5 flex items-baseline justify-between">
          <span className="text-2xs font-semibold uppercase tracking-wider text-subtle">
            Score composition
          </span>
          <span className="tabular text-2xs text-muted-foreground">
            {formatNumber(totalContribution, 1)} of {formatNumber(score ?? totalContribution, 1)}{' '}
            points explained
          </span>
        </div>
        <div
          className="flex h-2.5 w-full overflow-hidden rounded-full bg-surface-muted"
          role="img"
          aria-label={`Risk score composition across ${ordered.length} factors`}
        >
          {ordered.map((factor, index) => {
            const share = totalContribution > 0 ? factor.contribution / totalContribution : 0;
            if (share <= 0) return null;
            return (
              <span
                key={factor.name}
                title={`${titleCase(factor.name)} — ${formatNumber(factor.contribution, 1)} pts (${formatPercent(share * 100, 0)} of total)`}
                className="block h-2.5 transition-[width] duration-500"
                style={{
                  width: `${share * 100}%`,
                  minWidth: '2px',
                  backgroundColor: CHART_COLORS[index % CHART_COLORS.length],
                }}
              />
            );
          })}
        </div>
      </div>

      {/* Per-factor detail. */}
      <ul className="flex flex-col divide-y divide-border">
        {ordered.map((factor, index) => {
          const normalisedPct = Math.max(0, Math.min(1, factor.normalized)) * 100;
          const level = riskLevelFromScore(normalisedPct);
          return (
            <li key={factor.name} className="flex flex-col gap-1.5 py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                <span
                  aria-hidden="true"
                  className="mt-1 size-2 shrink-0 rounded-sm"
                  style={{ backgroundColor: CHART_COLORS[index % CHART_COLORS.length] }}
                />
                <span className="text-sm font-medium text-foreground">
                  {titleCase(factor.name)}
                </span>
                <span className="rounded bg-surface-muted px-1.5 py-0.5 tabular text-2xs text-muted-foreground">
                  weight {formatPercent(factor.weight * 100, 0)}
                </span>
                <span className="ml-auto tabular text-sm font-semibold text-foreground">
                  +{formatNumber(factor.contribution, 1)}
                  <span className="ml-1 text-2xs font-normal text-subtle">pts</span>
                </span>
              </div>

              <p className="text-xs leading-relaxed text-muted-foreground">{factor.description}</p>

              <div className="flex items-center gap-3">
                <Progress
                  value={normalisedPct}
                  size="sm"
                  className="flex-1"
                  indicatorClassName={RISK_FILL_CLASS[level]}
                  label={`${titleCase(factor.name)} signal strength`}
                />
                <span className="w-28 shrink-0 text-right tabular text-2xs text-muted-foreground">
                  raw {formatNumber(factor.raw_value, factor.raw_value % 1 === 0 ? 0 : 2)} ·{' '}
                  {formatPercent(normalisedPct, 0)}
                </span>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default RiskFactorBars;
