import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/**
 * Shared chart chrome: a theme-styled tooltip surface and an HTML legend.
 *
 * The tooltip is deliberately plain HTML rather than Recharts' default so it
 * inherits the app's surface, border and ink tokens in both themes. Text always
 * wears text tokens — identity comes from the colour swatch beside it, never
 * from colouring the label.
 */

export interface TooltipEntry {
  name?: string | number;
  value?: number | string | Array<number | string>;
  color?: string;
  dataKey?: string | number;
}

export interface ChartTooltipProps {
  /** Injected by Recharts when it clones the `content` element. */
  active?: boolean;
  payload?: TooltipEntry[];
  label?: string | number;
  /** Formats the x-axis label shown as the tooltip heading. */
  labelFormatter?: (label: string) => string;
  /** Formats each series value. */
  valueFormatter?: (value: number) => string;
  /** Overrides the series name shown for a given dataKey. */
  nameFormatter?: (name: string) => string;
  /** Extra line under the entries, e.g. a total. */
  footer?: ReactNode;
}

export function ChartTooltip({
  active,
  payload,
  label,
  labelFormatter,
  valueFormatter,
  nameFormatter,
  footer,
}: ChartTooltipProps): JSX.Element | null {
  if (!active || !payload || payload.length === 0) return null;

  const heading = label === undefined ? null : labelFormatter ? labelFormatter(String(label)) : String(label);

  return (
    <div className="pointer-events-none min-w-[9rem] rounded-md border border-border bg-surface-raised px-2.5 py-2 shadow-overlay">
      {heading ? (
        <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-subtle">
          {heading}
        </p>
      ) : null}
      <ul className="space-y-1">
        {payload.map((entry, index) => {
          const rawName = String(entry.name ?? entry.dataKey ?? '');
          const numeric = typeof entry.value === 'number' ? entry.value : Number(entry.value);
          return (
            <li key={`${rawName}-${index}`} className="flex items-center justify-between gap-4">
              <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <span
                  aria-hidden="true"
                  className="size-2 shrink-0 rounded-[2px]"
                  style={{ backgroundColor: entry.color }}
                />
                {nameFormatter ? nameFormatter(rawName) : rawName}
              </span>
              <span className="tabular text-xs font-semibold text-foreground">
                {Number.isFinite(numeric)
                  ? valueFormatter
                    ? valueFormatter(numeric)
                    : numeric.toLocaleString('en-GB')
                  : String(entry.value ?? '—')}
              </span>
            </li>
          );
        })}
      </ul>
      {footer ? (
        <div className="mt-1.5 border-t border-border pt-1.5 text-2xs text-muted-foreground">
          {footer}
        </div>
      ) : null}
    </div>
  );
}

export interface ChartLegendItem {
  label: string;
  color: string;
  value?: string;
}

/**
 * HTML legend — always present for two or more series. Kept outside the SVG so
 * it wraps properly on narrow viewports and uses real text tokens.
 */
export function ChartLegend({
  items,
  className,
}: {
  items: ChartLegendItem[];
  className?: string;
}): JSX.Element {
  return (
    <ul className={cn('flex flex-wrap items-center gap-x-4 gap-y-1', className)}>
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <span
            aria-hidden="true"
            className="size-2 shrink-0 rounded-[2px]"
            style={{ backgroundColor: item.color }}
          />
          <span>{item.label}</span>
          {item.value ? (
            <span className="tabular font-semibold text-foreground">{item.value}</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** "2026-07-01" → "1 Jul" — compact enough for an axis tick. */
export function shortDate(iso: string): string {
  const parts = iso.split('T')[0]?.split('-');
  if (!parts || parts.length < 3) return iso;
  const date = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
}
