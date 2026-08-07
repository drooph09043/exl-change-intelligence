import { PlugZap, RefreshCw, ServerCrash, ShieldAlert } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ApiError } from '@/lib/api';
import { cn } from '@/lib/utils';

export interface ErrorStateProps {
  /** Anything thrown by `@/lib/api`; `ApiError` gets a tailored message. */
  error?: unknown;
  onRetry?: () => void;
  /** Overrides the derived headline. */
  title?: string;
  className?: string;
}

interface Derived {
  title: string;
  message: string;
  icon: LucideIcon;
  code?: string;
}

function derive(error: unknown): Derived {
  if (error instanceof ApiError) {
    if (error.code === 'network_error' || error.status === 0) {
      return {
        title: 'Cannot reach the API',
        message: error.message,
        icon: PlugZap,
        code: error.code,
      };
    }
    if (error.isUnauthorized) {
      return {
        title: 'Session expired',
        message: 'Sign in again to continue.',
        icon: ShieldAlert,
        code: error.code,
      };
    }
    return {
      title: error.isNotFound ? 'Not found' : 'Something went wrong',
      message: error.message,
      icon: ServerCrash,
      code: error.code,
    };
  }

  return {
    title: 'Something went wrong',
    message: error instanceof Error ? error.message : 'An unexpected error occurred.',
    icon: ServerCrash,
  };
}

export function ErrorState({ error, onRetry, title, className }: ErrorStateProps): JSX.Element {
  const derived = derive(error);
  const Icon = derived.icon;

  return (
    <div
      role="alert"
      className={cn(
        'flex flex-col items-center justify-center gap-2 rounded-lg border border-red-200 bg-red-50/60 px-6 py-10 text-center dark:border-red-500/30 dark:bg-red-500/5',
        className,
      )}
    >
      <span className="mb-1 flex size-10 items-center justify-center rounded-full bg-red-100 text-red-600 dark:bg-red-500/15 dark:text-red-400">
        <Icon className="size-5" aria-hidden="true" />
      </span>
      <p className="text-sm font-semibold text-foreground">{title ?? derived.title}</p>
      <p className="max-w-md text-xs leading-relaxed text-muted-foreground">{derived.message}</p>
      {derived.code ? (
        <p className="text-2xs uppercase tracking-wider text-subtle">{derived.code}</p>
      ) : null}
      {onRetry ? (
        <Button variant="secondary" size="sm" className="mt-2" onClick={onRetry}>
          <RefreshCw aria-hidden="true" />
          Try again
        </Button>
      ) : null}
    </div>
  );
}
