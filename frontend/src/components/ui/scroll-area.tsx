import { forwardRef, type HTMLAttributes } from 'react';
import { cn } from '@/lib/utils';

export interface ScrollAreaProps extends HTMLAttributes<HTMLDivElement> {
  orientation?: 'vertical' | 'horizontal' | 'both';
}

export const ScrollArea = forwardRef<HTMLDivElement, ScrollAreaProps>(function ScrollArea(
  { className, orientation = 'vertical', children, ...props },
  ref,
) {
  return (
    <div
      ref={ref}
      tabIndex={0}
      className={cn(
        'relative focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
        orientation === 'vertical' && 'overflow-y-auto overflow-x-hidden',
        orientation === 'horizontal' && 'overflow-x-auto overflow-y-hidden',
        orientation === 'both' && 'overflow-auto',
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
});
