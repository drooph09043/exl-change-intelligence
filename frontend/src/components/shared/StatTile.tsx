import { ArrowDownRight, ArrowRight, ArrowUpRight, Info } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { Tooltip } from '@/components/ui/tooltip';
import { cn, formatNumber } from '@/lib/utils';

export type StatTone = 'default' | 'primary' | 'accent' | 'success' | 'warning' | 'danger';

/** Tone drives the icon chip only — never the value text (dataviz: text wears text tokens). */
const TONE_CHIP: Record<StatTone, string> = {
  default: 'bg-surface-muted text-muted-foreground',
  primary: 'bg-primary-soft text-primary dark:text-accent',
  accent: 'bg-accent-soft text-accent',
  success: 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-400',
  warning: 'bg-amber-50 text-amber-600 dark:bg-amber-500/10 dark:text-amber-400',
  danger: 'bg-red-50 text-red-600 dark:bg-red-500/10 dark:text-red-400',
};

export interface StatTileProps {
  label: string;
  value: string | number;
  /**
   * A signed number renders as `▲ 12.4%` with direction colouring; a string is
   * rendered verbatim (already formatted upstream).
   */
  delta?: number | string;
  /** What the delta is measured against, e.g. "vs last 30 days". */
  deltaLabel?: string;
  /** Which direction is good. `neutral` renders the delta in muted ink. */
  deltaGoodDirection?: 'up' | 'down' | 'neutral';
  icon?: LucideIcon;
  /** Explanatory text behind an info affordance. */
  hint?: string;
  tone?: StatTone;
  className?: string;
}

/**
 * A single figure. The form for "one number is the answer" — no plot, so no
 * hover layer required (dataviz choosing-a-form).
 */
export function StatTile({
  label,
  value,
  delta,
  deltaLabel,
  deltaGoodDirection = 'up',
  icon: Icon,
  hint,
  tone = 'default',
  className,
}: StatTileProps): JSX.Element {
  const numericDelta = typeof delta === 'number' ? delta : null;
  const isFlat = numericDelta !== null && Math.abs(numericDelta) < 0.05;
  const DeltaIcon = isFlat ? ArrowRight : numericDelta !== null && numericDelta > 0 ? ArrowUpRight : ArrowDownRight;

  const deltaTone = (() => {
    if (numericDelta === null || isFlat || deltaGoodDirection === 'neutral') {
      return 'text-muted-foreground';
    }
    const isGood = deltaGoodDirection === 'up' ? numericDelta > 0 : numericDelta < 0;
    return isGood
      ? 'text-emerald-600 dark:text-emerald-400'
      : 'text-red-600 dark:text-red-400';
  })();

  return (
    <Card className={cn('flex flex-col gap-2 p-4 hover:shadow-raised', className)}>
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <p className="text-xs font-medium text-muted-foreground">{label}</p>
          {hint ? (
            <Tooltip content={hint}>
              <Info className="size-3 text-subtle" aria-label={hint} />
            </Tooltip>
          ) : null}
        </div>
        {Icon ? (
          <span
            className={cn(
              'inline-flex size-8 shrink-0 items-center justify-center rounded-md',
              TONE_CHIP[tone],
            )}
          >
            <Icon className="size-4" aria-hidden="true" />
          </span>
        ) : null}
      </div>

      {/* Proportional figures: a large standalone value, not a column. */}
      <p className="text-2xl font-semibold leading-none tracking-tight text-foreground">
        {typeof value === 'number' ? formatNumber(value) : value}
      </p>

      {delta !== undefined || deltaLabel ? (
        <p className="flex items-center gap-1 text-xs">
          {delta !== undefined ? (
            <span className={cn('inline-flex items-center gap-0.5 font-medium', deltaTone)}>
              {numericDelta !== null ? (
                <>
                  <DeltaIcon className="size-3" aria-hidden="true" />
                  {`${numericDelta > 0 && !isFlat ? '+' : ''}${formatNumber(numericDelta, 1)}%`}
                </>
              ) : (
                delta
              )}
            </span>
          ) : null}
          {deltaLabel ? <span className="text-subtle">{deltaLabel}</span> : null}
        </p>
      ) : null}
    </Card>
  );
}
