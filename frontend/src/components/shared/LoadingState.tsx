import { Loader2 } from 'lucide-react';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';

export interface LoadingStateProps {
  /** Announced to screen readers and shown under the spinner. */
  label?: string;
  /**
   * `skeleton` mimics the shape of the content that is coming (preferred for
   * lists and cards); `spinner` is for short, indeterminate waits.
   */
  variant?: 'skeleton' | 'spinner';
  /** Skeleton rows to draw. */
  rows?: number;
  className?: string;
}

export function LoadingState({
  label = 'Loading…',
  variant = 'skeleton',
  rows = 4,
  className,
}: LoadingStateProps): JSX.Element {
  if (variant === 'spinner') {
    return (
      <div
        role="status"
        aria-live="polite"
        className={cn(
          'flex flex-col items-center justify-center gap-2 px-6 py-12 text-muted-foreground',
          className,
        )}
      >
        <Loader2 className="size-5 animate-spin" aria-hidden="true" />
        <p className="text-xs">{label}</p>
      </div>
    );
  }

  return (
    <div role="status" aria-live="polite" aria-busy="true" className={cn('space-y-3', className)}>
      <span className="sr-only">{label}</span>
      <Skeleton className="h-5 w-48" />
      {Array.from({ length: Math.max(1, rows) }, (_, index) => (
        <Skeleton key={index} className="h-11 w-full" />
      ))}
    </div>
  );
}
