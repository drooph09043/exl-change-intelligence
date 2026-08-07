import { AlertOctagon, AlertTriangle, CheckCircle2, Flame } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { RISK_COLORS, RISK_LABELS } from '@/lib/constants';
import { cn, formatNumber } from '@/lib/utils';
import type { RiskLevel } from '@/types/api';

/**
 * The risk status scale. Never colour-alone: every badge carries an icon and a
 * text label so it survives CVD, greyscale print and forced-colors.
 */
const RISK_ICON: Record<RiskLevel, LucideIcon> = {
  low: CheckCircle2,
  medium: AlertTriangle,
  high: AlertOctagon,
  critical: Flame,
};

export interface RiskBadgeProps {
  level: RiskLevel;
  /** Optional 0–100 score rendered alongside the label. */
  score?: number;
  size?: 'sm' | 'md';
  className?: string;
}

export function RiskBadge({ level, score, size = 'md', className }: RiskBadgeProps): JSX.Element {
  const tokens = RISK_COLORS[level];
  const Icon = RISK_ICON[level];

  return (
    <Badge
      size={size}
      className={cn(tokens.bg, tokens.text, tokens.border, className)}
      title={`${RISK_LABELS[level]} risk${score === undefined ? '' : ` — score ${formatNumber(score, 1)}`}`}
    >
      <Icon aria-hidden="true" />
      <span>{RISK_LABELS[level]}</span>
      {score === undefined ? null : (
        <span className="tabular opacity-80">{formatNumber(score, 1)}</span>
      )}
      <span className="sr-only">risk</span>
    </Badge>
  );
}
