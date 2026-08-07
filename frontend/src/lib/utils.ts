import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
import { format, formatDistanceToNowStrict, isValid, parseISO } from 'date-fns';

/** Tailwind-aware class joiner. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

function safeParse(iso: string): Date | null {
  if (!iso) return null;
  const parsed = parseISO(iso);
  return isValid(parsed) ? parsed : null;
}

export function formatNumber(n: number, digits = 0): string {
  if (!Number.isFinite(n)) return '—';
  return n.toLocaleString('en-GB', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/** 1.2K / 3.4M / 1.1B — for stat tiles and axis ticks. */
export function formatCompact(n: number): string {
  if (!Number.isFinite(n)) return '—';
  const abs = Math.abs(n);
  if (abs < 1000) return formatNumber(n, Number.isInteger(n) ? 0 : 1);
  const units: Array<[number, string]> = [
    [1e12, 'T'],
    [1e9, 'B'],
    [1e6, 'M'],
    [1e3, 'K'],
  ];
  for (const [threshold, suffix] of units) {
    if (abs >= threshold) {
      const scaled = n / threshold;
      const decimals = Math.abs(scaled) >= 100 ? 0 : 1;
      return `${parseFloat(scaled.toFixed(decimals))}${suffix}`;
    }
  }
  return formatNumber(n);
}

export function formatCurrency(n: number): string {
  if (!Number.isFinite(n)) return '—';
  const abs = Math.abs(n);
  if (abs >= 1000) return `$${formatCompact(n)}`;
  return n.toLocaleString('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 0,
  });
}

export function formatPercent(n: number, digits = 1): string {
  if (!Number.isFinite(n)) return '—';
  return `${formatNumber(n, digits)}%`;
}

/** "6 Aug 2026" */
export function formatDate(iso: string): string {
  const date = safeParse(iso);
  return date ? format(date, 'd MMM yyyy') : '—';
}

/** "6 Aug 2026, 14:32" */
export function formatDateTime(iso: string): string {
  const date = safeParse(iso);
  return date ? format(date, "d MMM yyyy, HH:mm") : '—';
}

/** "3h ago" / "in 2d" */
export function formatRelativeTime(iso: string): string {
  const date = safeParse(iso);
  if (!date) return '—';
  const distance = formatDistanceToNowStrict(date, { addSuffix: true })
    .replace(' seconds', 's')
    .replace(' second', 's')
    .replace(' minutes', 'm')
    .replace(' minute', 'm')
    .replace(' hours', 'h')
    .replace(' hour', 'h')
    .replace(' days', 'd')
    .replace(' day', 'd')
    .replace(' months', 'mo')
    .replace(' month', 'mo')
    .replace(' years', 'y')
    .replace(' year', 'y');
  return distance;
}

/** "column_added" -> "Column Added"; "ml_model" -> "Ml Model" */
export function titleCase(s: string): string {
  if (!s) return '';
  return s
    .replace(/[_-]+/g, ' ')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .trim()
    .split(/\s+/)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(' ');
}

/** Initials for an avatar: "Dana Garg" -> "DG". */
export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

/** Truncate with an ellipsis, never mid-render surprise. */
export function truncate(s: string, max: number): string {
  return s.length <= max ? s : `${s.slice(0, Math.max(0, max - 1))}…`;
}
