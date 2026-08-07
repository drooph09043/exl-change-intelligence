import { CircleCheck, CircleSlash, TriangleAlert } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { SEVERITY_META } from '@/lib/constants';
import { cn } from '@/lib/utils';
import type { BreakingSeverity } from '@/types/api';

const SEVERITY_ICON: Record<BreakingSeverity, LucideIcon> = {
  breaking: CircleSlash,
  potentially_breaking: TriangleAlert,
  non_breaking: CircleCheck,
};

export interface SeverityBadgeProps {
  severity: BreakingSeverity;
  size?: 'sm' | 'md';
  className?: string;
}

/** Breaking-change severity — status scale, always icon + label. */
export function SeverityBadge({
  severity,
  size = 'sm',
  className,
}: SeverityBadgeProps): JSX.Element {
  const meta = SEVERITY_META[severity];
  const Icon = SEVERITY_ICON[severity];

  return (
    <Badge
      size={size}
      className={cn(meta.bg, meta.text, meta.border, className)}
      title={meta.description}
    >
      <Icon aria-hidden="true" />
      {meta.label}
    </Badge>
  );
}
