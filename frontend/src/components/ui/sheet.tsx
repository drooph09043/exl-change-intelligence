/**
 * Slide-over panel. Same mechanics as `dialog.tsx` (portal, focus trap, Escape,
 * scroll lock) but anchored to an edge — used for the mobile navigation drawer
 * and for detail side panels that must not lose the page behind them.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type HTMLAttributes,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { cn } from '@/lib/utils';

export type SheetSide = 'left' | 'right' | 'top' | 'bottom';

interface SheetContextValue {
  open: boolean;
  setOpen: (open: boolean) => void;
  titleId: string;
  descriptionId: string;
}

const SheetContext = createContext<SheetContextValue | null>(null);

function useSheetContext(component: string): SheetContextValue {
  const context = useContext(SheetContext);
  if (!context) throw new Error(`<${component}> must be used inside <Sheet>`);
  return context;
}

export interface SheetProps {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  children: ReactNode;
}

export function Sheet({
  open: controlled,
  defaultOpen = false,
  onOpenChange,
  children,
}: SheetProps): JSX.Element {
  const [uncontrolled, setUncontrolled] = useState(defaultOpen);
  const baseId = useId();
  const open = controlled ?? uncontrolled;

  const setOpen = useCallback(
    (next: boolean) => {
      if (controlled === undefined) setUncontrolled(next);
      onOpenChange?.(next);
    },
    [controlled, onOpenChange],
  );

  const value = useMemo<SheetContextValue>(
    () => ({
      open,
      setOpen,
      titleId: `${baseId}-title`,
      descriptionId: `${baseId}-description`,
    }),
    [open, setOpen, baseId],
  );

  return <SheetContext.Provider value={value}>{children}</SheetContext.Provider>;
}

export function SheetTrigger({
  children,
  className,
  onClick,
  ...props
}: HTMLAttributes<HTMLSpanElement>): JSX.Element {
  const { setOpen } = useSheetContext('SheetTrigger');
  return (
    <span
      className={cn('contents', className)}
      onClick={(event) => {
        onClick?.(event);
        setOpen(true);
      }}
      {...props}
    >
      {children}
    </span>
  );
}

const SIDE_CLASSES: Record<SheetSide, string> = {
  left: 'inset-y-0 left-0 h-full w-[19rem] max-w-[85vw] border-r',
  right: 'inset-y-0 right-0 h-full w-[24rem] max-w-[90vw] border-l',
  top: 'inset-x-0 top-0 w-full border-b',
  bottom: 'inset-x-0 bottom-0 w-full border-t',
};

const SIDE_ANIMATION: Record<SheetSide, string> = {
  left: 'animate-fade-in',
  right: 'animate-slide-in-right',
  top: 'animate-fade-in',
  bottom: 'animate-slide-up',
};

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface SheetContentProps {
  children: ReactNode;
  className?: string;
  side?: SheetSide;
  hideClose?: boolean;
}

export function SheetContent({
  children,
  className,
  side = 'right',
  hideClose = false,
}: SheetContentProps): JSX.Element | null {
  const { open, setOpen, titleId, descriptionId } = useSheetContext('SheetContent');
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;

    const previouslyFocused = document.activeElement as HTMLElement | null;
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';

    const timer = window.setTimeout(() => {
      const first = panelRef.current?.querySelector<HTMLElement>(FOCUSABLE);
      (first ?? panelRef.current)?.focus();
    }, 0);

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener('keydown', onKeyDown);

    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = overflow;
      previouslyFocused?.focus?.();
    };
  }, [open, setOpen]);

  const trapTab = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Tab' || !panelRef.current) return;
    const focusable = Array.from(panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
      (element) => element.offsetParent !== null,
    );
    if (focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  if (!open) return null;

  return createPortal(
    <div className="fixed inset-0 z-50">
      <div
        className="absolute inset-0 animate-fade-in bg-slate-950/50 backdrop-blur-[2px]"
        onClick={() => setOpen(false)}
        aria-hidden="true"
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        tabIndex={-1}
        onKeyDown={trapTab}
        className={cn(
          'absolute flex flex-col border-border bg-surface shadow-overlay focus-visible:outline-none',
          SIDE_CLASSES[side],
          SIDE_ANIMATION[side],
          className,
        )}
      >
        {hideClose ? null : (
          <button
            type="button"
            onClick={() => setOpen(false)}
            aria-label="Close panel"
            className="absolute right-3 top-3 inline-flex size-8 items-center justify-center rounded-md text-subtle transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        )}
        {children}
      </div>
    </div>,
    document.body,
  );
}

export function SheetHeader({ className, ...props }: HTMLAttributes<HTMLDivElement>): JSX.Element {
  return (
    <div
      className={cn('flex flex-col gap-1 border-b border-border px-4 py-4 pr-12', className)}
      {...props}
    />
  );
}

export function SheetTitle({
  className,
  ...props
}: HTMLAttributes<HTMLHeadingElement>): JSX.Element {
  const { titleId } = useSheetContext('SheetTitle');
  return (
    <h2
      id={titleId}
      className={cn('text-sm font-semibold leading-tight tracking-tight text-foreground', className)}
      {...props}
    />
  );
}

export function SheetDescription({
  className,
  ...props
}: HTMLAttributes<HTMLParagraphElement>): JSX.Element {
  const { descriptionId } = useSheetContext('SheetDescription');
  return (
    <p
      id={descriptionId}
      className={cn('text-xs leading-relaxed text-muted-foreground', className)}
      {...props}
    />
  );
}

export function SheetBody({ className, ...props }: HTMLAttributes<HTMLDivElement>): JSX.Element {
  return <div className={cn('flex-1 overflow-y-auto px-4 py-4', className)} {...props} />;
}

export function SheetFooter({ className, ...props }: HTMLAttributes<HTMLDivElement>): JSX.Element {
  return (
    <div
      className={cn('flex items-center justify-end gap-2 border-t border-border px-4 py-3', className)}
      {...props}
    />
  );
}

export function SheetClose({
  children,
  className,
  onClick,
  ...props
}: HTMLAttributes<HTMLSpanElement>): JSX.Element {
  const { setOpen } = useSheetContext('SheetClose');
  return (
    <span
      className={cn('contents', className)}
      onClick={(event) => {
        onClick?.(event);
        setOpen(false);
      }}
      {...props}
    >
      {children}
    </span>
  );
}
