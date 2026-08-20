import { Bot } from 'lucide-react';

import { ProposalCard, type ChatProposal } from '@/components/chat/ProposalCard';
import { Avatar } from '@/components/ui/avatar';
import { CitationChip } from '@/components/chat/CitationChip';
import { cn, formatRelativeTime } from '@/lib/utils';
import type { ChatCitation } from '@/types/api';

export interface DisplayChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  citations?: ChatCitation[];
  createdAt: string;
  /** True while waiting on the mutation response for this turn. */
  pending?: boolean;
  /** True if the send failed — rendered as an inline error, not a crash. */
  failed?: boolean;
  /** A schema change the assistant proposed; rendered for approval. */
  proposal?: ChatProposal | null;
  /** Answered by the deterministic analyser rather than a hosted model. */
  isOffline?: boolean;
}

interface ChatMessageBubbleProps {
  message: DisplayChatMessage;
  userName: string;
  userColor?: string;
}

export function ChatMessageBubble({ message, userName, userColor }: ChatMessageBubbleProps): JSX.Element {
  const isUser = message.role === 'user';

  return (
    <div className={cn('flex items-start gap-2.5', isUser && 'flex-row-reverse')}>
      {isUser ? (
        <Avatar name={userName} color={userColor} size="sm" />
      ) : (
        <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground">
          <Bot className="size-3.5" aria-hidden="true" />
        </span>
      )}

      <div className={cn('flex max-w-[85%] flex-col gap-1.5', isUser && 'items-end')}>
        <div
          className={cn(
            'rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed shadow-card',
            isUser
              ? 'rounded-tr-sm bg-primary text-primary-foreground'
              : 'rounded-tl-sm border border-border bg-surface text-foreground',
            message.failed && 'border-red-300 bg-red-50 text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300',
          )}
        >
          {message.pending ? (
            <span className="flex items-center gap-1 py-0.5" aria-live="polite">
              <span className="sr-only">Thinking…</span>
              <span className="flex gap-1">
                {[0, 1, 2].map((dot) => (
                  <span
                    key={dot}
                    className="size-1.5 animate-pulse rounded-full bg-current opacity-60"
                    style={{ animationDelay: `${dot * 150}ms` }}
                  />
                ))}
              </span>
            </span>
          ) : (
            <p className="whitespace-pre-wrap break-words">{message.content}</p>
          )}
        </div>

        {!message.pending && message.isOffline ? (
          <p
            className="mt-2 text-[11px] text-muted-foreground"
            title="No hosted model answered this. Either none is configured, or the configured one is unreachable — check the server log for the provider health check."
          >
            Answered by the deterministic analyser — no model was used.
          </p>
        ) : null}

        {!message.pending && message.proposal ? (
          <ProposalCard proposal={message.proposal} />
        ) : null}

        {!message.pending && message.citations && message.citations.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {message.citations.map((citation) => (
              <CitationChip key={citation.asset_id} citation={citation} />
            ))}
          </div>
        ) : null}

        {!message.pending ? (
          <span className="text-2xs text-subtle">{formatRelativeTime(message.createdAt)}</span>
        ) : null}
      </div>
    </div>
  );
}
