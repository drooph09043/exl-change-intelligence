import { useState, type FormEvent, type KeyboardEvent } from 'react';
import { SendHorizontal } from 'lucide-react';
import { Textarea } from '@/components/ui/textarea';
import { Button } from '@/components/ui/button';

interface ChatComposerProps {
  onSend: (message: string) => void;
  disabled?: boolean;
}

/** Message input — Enter sends, Shift+Enter inserts a newline. */
export function ChatComposer({ onSend, disabled = false }: ChatComposerProps): JSX.Element {
  const [value, setValue] = useState('');

  const submit = (): void => {
    const trimmed = value.trim();
    if (!trimmed || disabled) return;
    onSend(trimmed);
    setValue('');
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    submit();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <form onSubmit={handleSubmit} className="flex items-end gap-2 border-t border-border bg-surface p-3">
      <Textarea
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="Ask about impact, lineage, or how to migrate safely…"
        aria-label="Chat message"
        rows={1}
        className="max-h-32 min-h-9 flex-1 resize-none"
        disabled={disabled}
      />
      <Button type="submit" size="icon" disabled={disabled || value.trim().length === 0} aria-label="Send message">
        <SendHorizontal aria-hidden="true" />
      </Button>
    </form>
  );
}
