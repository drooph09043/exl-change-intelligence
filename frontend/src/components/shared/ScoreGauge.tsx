import { useId } from 'react';
import { RISK_COLORS, riskLevelFromScore } from '@/lib/constants';
import { cn, formatNumber } from '@/lib/utils';

/**
 * Radial meter for a single 0–100 score.
 *
 * The fill carries severity and the unfilled track is a lighter step of the very
 * same hue, so state reads across the whole arc rather than only where the fill
 * stops (dataviz meter spec). The figure in the middle is proportional, not
 * tabular — it is a standalone display number, not a column.
 */

export type ScoreScale = 'positive' | 'risk';

/** Higher is better. */
function positiveHex(value: number): string {
  if (value >= 80) return RISK_COLORS.low.hex;
  if (value >= 60) return RISK_COLORS.medium.hex;
  if (value >= 40) return RISK_COLORS.high.hex;
  return RISK_COLORS.critical.hex;
}

function positiveLabel(value: number): string {
  if (value >= 80) return 'Strong';
  if (value >= 60) return 'Fair';
  if (value >= 40) return 'Weak';
  return 'Critical';
}

export interface ScoreGaugeProps {
  /** 0–100. */
  value: number;
  label: string;
  /** Outer diameter in px. */
  size?: number;
  /** `positive` = higher is better (trust, confidence); `risk` = higher is worse. */
  scale?: ScoreScale;
  /** Override the computed severity colour. */
  hex?: string;
  /** Small line under the label, e.g. "across 148 monitored assets". */
  caption?: string;
  /** Suppress the qualitative word under the number. */
  hideQualifier?: boolean;
  className?: string;
}

const SWEEP_DEGREES = 260;

export function ScoreGauge({
  value,
  label,
  size = 148,
  scale = 'positive',
  hex,
  caption,
  hideQualifier = false,
  className,
}: ScoreGaugeProps): JSX.Element {
  const gradientId = useId();
  const safe = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;

  const riskLevel = riskLevelFromScore(safe);
  const color = hex ?? (scale === 'risk' ? RISK_COLORS[riskLevel].hex : positiveHex(safe));
  const qualifier =
    scale === 'risk'
      ? `${riskLevel.charAt(0).toUpperCase()}${riskLevel.slice(1)} risk`
      : positiveLabel(safe);

  const stroke = Math.max(8, Math.round(size * 0.085));
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const arcLength = circumference * (SWEEP_DEGREES / 360);
  const filled = arcLength * (safe / 100);
  const rotation = 90 + (360 - SWEEP_DEGREES) / 2;

  return (
    <div className={cn('flex flex-col items-center gap-2', className)}>
      <div className="relative" style={{ width: size, height: size }}>
        <svg
          width={size}
          height={size}
          viewBox={`0 0 ${size} ${size}`}
          role="img"
          aria-label={`${label}: ${formatNumber(safe, 1)} out of 100 — ${qualifier}`}
        >
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.75} />
              <stop offset="100%" stopColor={color} stopOpacity={1} />
            </linearGradient>
          </defs>
          <g transform={`rotate(${rotation} ${size / 2} ${size / 2})`}>
            {/* Track — same hue, lighter step. */}
            <circle
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              stroke={color}
              strokeOpacity={0.15}
              strokeWidth={stroke}
              strokeLinecap="round"
              strokeDasharray={`${arcLength} ${circumference - arcLength}`}
            />
            <circle
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              stroke={`url(#${gradientId})`}
              strokeWidth={stroke}
              strokeLinecap="round"
              strokeDasharray={`${filled} ${circumference - filled}`}
              className="transition-[stroke-dasharray] duration-700 ease-out"
            />
          </g>
        </svg>

        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
          <span
            className="font-semibold leading-none tracking-tight text-foreground"
            style={{ fontSize: Math.round(size * 0.26) }}
          >
            {formatNumber(safe, 1)}
          </span>
          {hideQualifier ? null : (
            <span className="mt-1 text-2xs font-medium uppercase tracking-wider text-subtle">
              {qualifier}
            </span>
          )}
        </div>
      </div>

      <div className="text-center">
        <p className="text-sm font-semibold text-foreground">{label}</p>
        {caption ? <p className="mt-0.5 text-xs text-muted-foreground">{caption}</p> : null}
      </div>
    </div>
  );
}
