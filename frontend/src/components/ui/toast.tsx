/**
 * Toast notifications.
 *
 *   const { toast } = useToast();
 *   toast({ title: 'Analysis complete', variant: 'success' });
 *
 * Mounted once in `App.tsx` via `<ToastProvider>`. Toasts live in an
 * `aria-live` region so they are announced without stealing focus.
 */

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';

export type ToastVariant = 'default' | 'success' | 'warning' | 'danger' | 'info';

export interface ToastOptions {
  title: string;
  description?: string;
  variant?: ToastVariant;
  /** Milliseconds on screen; `0` keeps it until dismissed. */
  duration?: number;
}

interface ToastRecord extends Required<Omit<ToastOptions, 'description'>> {
  id: string;
  description?: string;
}

interface ToastContextValue {
  toast: (options: ToastOptions) => string;
  dismiss: (id: string) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

const VARIANT_ICON: Record<ToastVariant, LucideIcon> = {
  default: Info,
  info: Info,
  success: CheckCircle2,
  warning: AlertTriangle,
  danger: XCircle,
};

const VARIANT_CLASSES: Record<ToastVariant, string> = {
  default: 'border-border [&_[data-toast-icon]]:text-muted-foreground',
  info: 'border-primary/25 [&_[data-toast-icon]]:text-primary dark:[&_[data-toast-icon]]:text-accent',
  success:
    'border-emerald-200 dark:border-emerald-500/30 [&_[data-toast-icon]]:text-emerald-600 dark:[&_[data-toast-icon]]:text-emerald-400',
  warning:
    'border-amber-200 dark:border-amber-500/30 [&_[data-toast-icon]]:text-amber-600 dark:[&_[data-toast-icon]]:text-amber-400',
  danger:
    'border-red-200 dark:border-red-500/30 [&_[data-toast-icon]]:text-red-600 dark:[&_[data-toast-icon]]:text-red-400',
};

const DEFAULT_DURATION = 5000;
const MAX_VISIBLE = 4;

export function ToastProvider({ children }: { children: ReactNode }): JSX.Element {
  const [toasts, setToasts] = useState<ToastRecord[]>([]);
  const timers = useRef<Map<string, number>>(new Map());
  const counter = useRef(0);

  const dismiss = useCallback((id: string) => {
    const timer = timers.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timers.current.delete(id);
    }
    setToasts((current) => current.filter((entry) => entry.id !== id));
  }, []);

  const toast = useCallback(
    ({ title, description, variant = 'default', duration = DEFAULT_DURATION }: ToastOptions) => {
      counter.current += 1;
      const id = `toast-${counter.current}`;
      setToasts((current) => [...current, { id, title, description, variant, duration }].slice(-MAX_VISIBLE));

      if (duration > 0) {
        const timer = window.setTimeout(() => dismiss(id), duration);
        timers.current.set(id, timer);
      }
      return id;
    },
    [dismiss],
  );

  const value = useMemo<ToastContextValue>(() => ({ toast, dismiss }), [toast, dismiss]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      {typeof document === 'undefined'
        ? null
        : createPortal(
            <div
              role="region"
              aria-label="Notifications"
              className="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2"
            >
              {toasts.map((entry) => {
                const Icon = VARIANT_ICON[entry.variant];
                return (
                  <div
                    key={entry.id}
                    role="status"
                    aria-live="polite"
                    className={cn(
                      'pointer-events-auto flex animate-slide-in-right items-start gap-3 rounded-lg border bg-surface-raised p-3 shadow-overlay',
                      VARIANT_CLASSES[entry.variant],
                    )}
                  >
                    <Icon data-toast-icon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold leading-tight text-foreground">
                        {entry.title}
                      </p>
                      {entry.description ? (
                        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                          {entry.description}
                        </p>
                      ) : null}
                    </div>
                    <button
                      type="button"
                      onClick={() => dismiss(entry.id)}
                      aria-label={`Dismiss: ${entry.title}`}
                      className="-mr-1 -mt-1 inline-flex size-6 shrink-0 items-center justify-center rounded text-subtle transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <X className="size-3.5" aria-hidden="true" />
                    </button>
                  </div>
                );
              })}
            </div>,
            document.body,
          )}
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const context = useContext(ToastContext);
  if (!context) throw new Error('useToast must be used inside <ToastProvider>');
  return context;
}
