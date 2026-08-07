import { cn } from '@/lib/utils';

export interface ProgressProps {
  /** 0–100. */
  value: number;
  max?: number;
  className?: string;
  /** Bar fill colour; defaults to the brand primary. */
  indicatorClassName?: string;
  label?: string;
  size?: 'sm' | 'md';
}

/**
 * Meter. The unfilled track is a lighter step of the same ramp so state reads
 * across the whole bar (dataviz "meter" spec).
 */
export function Progress({
  value,
  max = 100,
  className,
  indicatorClassName,
  label,
  size = 'md',
}: ProgressProps): JSX.Element {
  const clamped = Math.max(0, Math.min(max, Number.isFinite(value) ? value : 0));
  const pct = max > 0 ? (clamped / max) * 100 : 0;

  return (
    <div
      role="progressbar"
      aria-valuenow={Math.round(clamped)}
      aria-valuemin={0}
      aria-valuemax={max}
      aria-label={label}
      className={cn(
        'w-full overflow-hidden rounded-full bg-primary-soft',
        size === 'sm' ? 'h-1.5' : 'h-2',
        className,
      )}
    >
      <div
        className={cn('h-full rounded-full bg-primary transition-[width] duration-500 ease-out', indicatorClassName)}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}
