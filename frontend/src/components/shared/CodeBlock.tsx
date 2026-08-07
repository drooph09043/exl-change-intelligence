import { useCallback, useState } from 'react';
import { Check, Copy, FileCode2 } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface CodeBlockProps {
  code: string;
  /** Shown in the header chip, e.g. `sql`, `bash`, `json`. */
  language?: string;
  filename?: string;
  /** Render line numbers in a gutter. */
  showLineNumbers?: boolean;
  /** Max height before the block scrolls internally. */
  maxHeight?: number;
  className?: string;
}

/**
 * Monospace block for migration SQL, rollback SQL and payloads. Copy-to-clipboard
 * is the point — a reviewer must be able to lift the statement without retyping.
 */
export function CodeBlock({
  code,
  language,
  filename,
  showLineNumbers = false,
  maxHeight = 420,
  className,
}: CodeBlockProps): JSX.Element {
  const [copied, setCopied] = useState(false);
  const lines = code.replace(/\s+$/, '').split('\n');

  const copy = useCallback(() => {
    void navigator.clipboard
      ?.writeText(code)
      .then(() => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1800);
      })
      .catch(() => setCopied(false));
  }, [code]);

  return (
    <figure
      className={cn('overflow-hidden rounded-md border border-border bg-surface-muted', className)}
    >
      <figcaption className="flex items-center justify-between gap-2 border-b border-border bg-surface px-3 py-1.5">
        <span className="flex min-w-0 items-center gap-1.5 text-2xs text-muted-foreground">
          <FileCode2 className="size-3.5 shrink-0 text-subtle" aria-hidden="true" />
          <span className="truncate font-medium">{filename ?? language ?? 'snippet'}</span>
          {filename && language ? (
            <span className="shrink-0 rounded border border-border px-1 uppercase tracking-wider text-subtle">
              {language}
            </span>
          ) : null}
        </span>
        <button
          type="button"
          onClick={copy}
          className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-2xs font-medium text-muted-foreground transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-label={copied ? 'Copied to clipboard' : 'Copy code to clipboard'}
        >
          {copied ? (
            <Check className="size-3 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
          ) : (
            <Copy className="size-3" aria-hidden="true" />
          )}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </figcaption>

      <div className="overflow-auto" style={{ maxHeight }}>
        <pre className="px-3 py-2.5 text-xs leading-relaxed">
          <code className="font-mono text-foreground">
            {showLineNumbers
              ? lines.map((line, index) => (
                  <span key={index} className="grid grid-cols-[2.25rem_1fr]">
                    <span className="tabular select-none pr-3 text-right text-subtle">
                      {index + 1}
                    </span>
                    <span className="whitespace-pre-wrap break-words">{line || ' '}</span>
                  </span>
                ))
              : code}
          </code>
        </pre>
      </div>
    </figure>
  );
}
