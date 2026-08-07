import { Sparkles } from 'lucide-react';
import { cn } from '@/lib/utils';

interface SuggestedQuestionsProps {
  questions: string[];
  onSelect: (question: string) => void;
  disabled?: boolean;
  label?: string;
  className?: string;
}

/** Clickable follow-up chips — sourced from `ChatResponse.suggested_questions`. */
export function SuggestedQuestions({
  questions,
  onSelect,
  disabled = false,
  label = 'Suggested questions',
  className,
}: SuggestedQuestionsProps): JSX.Element | null {
  if (questions.length === 0) return null;

  return (
    <div className={cn('flex flex-col gap-1.5', className)}>
      <p className="flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wide text-subtle">
        <Sparkles className="size-3.5" aria-hidden="true" />
        {label}
      </p>
      <div className="flex flex-wrap gap-1.5">
        {questions.map((question) => (
          <button
            key={question}
            type="button"
            disabled={disabled}
            onClick={() => onSelect(question)}
            className="rounded-full border border-border-strong bg-surface px-3 py-1.5 text-left text-xs font-medium text-foreground transition-colors hover:border-primary/40 hover:bg-primary-soft disabled:pointer-events-none disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {question}
          </button>
        ))}
      </div>
    </div>
  );
}
