import { useCallback, useEffect, useRef, useState } from 'react';
import { MessageCircleQuestion, RotateCcw } from 'lucide-react';
import { PageHeader } from '@/components/shared/PageHeader';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ScrollArea } from '@/components/ui/scroll-area';
import { EmptyState } from '@/components/ui/empty-state';
import { ChatMessageBubble, type DisplayChatMessage } from '@/components/chat/ChatMessageBubble';
import { ChatComposer } from '@/components/chat/ChatComposer';
import { SuggestedQuestions } from '@/components/chat/SuggestedQuestions';
import { useAuth } from '@/hooks/useAuth';
import { useChatSession, useSendChat } from '@/hooks/queries';

const SESSION_STORAGE_KEY = 'exl.chat.sessionId';

const DEMO_QUESTIONS = [
  'What breaks if I remove age?',
  'Why is deployment risky?',
  'How do I migrate safely?',
];

function readStoredSessionId(): string | null {
  try {
    return window.localStorage.getItem(SESSION_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredSessionId(sessionId: string | null): void {
  try {
    if (sessionId) window.localStorage.setItem(SESSION_STORAGE_KEY, sessionId);
    else window.localStorage.removeItem(SESSION_STORAGE_KEY);
  } catch {
    /* storage unavailable — the session still works in-memory for this tab */
  }
}

let messageCounter = 0;
function nextMessageId(): string {
  messageCounter += 1;
  return `local-${Date.now()}-${messageCounter}`;
}

export default function ChatPage(): JSX.Element {
  const { user } = useAuth();
  const [sessionId, setSessionId] = useState<string | null>(() => readStoredSessionId());
  const [messages, setMessages] = useState<DisplayChatMessage[]>([]);
  const [suggestedQuestions, setSuggestedQuestions] = useState<string[]>([]);
  const [historyRestored, setHistoryRestored] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  const sessionQuery = useChatSession(historyRestored ? null : sessionId);
  const sendChat = useSendChat();

  // Rehydrate a previous session's transcript on first load. Citations aren't
  // part of the persisted `ChatMessage` shape, so restored turns show text
  // only — new turns in this tab get full citation chips.
  useEffect(() => {
    if (historyRestored || !sessionQuery.data) return;
    const restored: DisplayChatMessage[] = sessionQuery.data.messages
      .filter((m) => m.role !== 'system')
      .map((m) => ({
        id: nextMessageId(),
        role: m.role as 'user' | 'assistant',
        content: m.content,
        createdAt: m.created_at,
      }));
    setMessages(restored);
    setHistoryRestored(true);
  }, [sessionQuery.data, historyRestored]);

  useEffect(() => {
    if (sessionQuery.isError) setHistoryRestored(true);
  }, [sessionQuery.isError]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages]);

  const sendMessage = useCallback(
    (text: string) => {
      const userMessage: DisplayChatMessage = {
        id: nextMessageId(),
        role: 'user',
        content: text,
        createdAt: new Date().toISOString(),
      };
      const pendingId = nextMessageId();
      const pendingMessage: DisplayChatMessage = {
        id: pendingId,
        role: 'assistant',
        content: '',
        createdAt: new Date().toISOString(),
        pending: true,
      };
      setMessages((current) => [...current, userMessage, pendingMessage]);
      setSuggestedQuestions([]);
      setHistoryRestored(true);

      sendChat.mutate(
        { message: text, session_id: sessionId ?? undefined },
        {
          onSuccess: (response) => {
            setSessionId(response.session_id);
            writeStoredSessionId(response.session_id);
            setSuggestedQuestions(response.suggested_questions);
            setMessages((current) =>
              current.map((m) =>
                m.id === pendingId
                  ? {
                      ...m,
                      pending: false,
                      content: response.answer,
                      citations: response.citations,
                      proposal: (response.proposal ?? null) as DisplayChatMessage['proposal'],
                      isOffline: response.is_offline ?? false,
                      createdAt: response.created_at,
                    }
                  : m,
              ),
            );
          },
          onError: (error) => {
            setMessages((current) =>
              current.map((m) =>
                m.id === pendingId
                  ? {
                      ...m,
                      pending: false,
                      failed: true,
                      content: error.message || 'Something went wrong answering that. Please try again.',
                    }
                  : m,
              ),
            );
          },
        },
      );
    },
    [sendChat, sessionId],
  );

  const handleNewConversation = useCallback(() => {
    setMessages([]);
    setSuggestedQuestions([]);
    setSessionId(null);
    writeStoredSessionId(null);
    setHistoryRestored(true);
  }, []);

  const isEmpty = messages.length === 0;

  return (
    <div className="flex h-[calc(100vh-7.5rem)] min-h-[520px] flex-col gap-4">
      <PageHeader
        title="Ask the change assistant"
        description="Grounded answers about lineage, blast radius, and safe migration — every claim cites a real asset."
        actions={
          <Button variant="outline" size="sm" onClick={handleNewConversation} disabled={isEmpty}>
            <RotateCcw aria-hidden="true" />
            New conversation
          </Button>
        }
      />

      <Card className="flex flex-1 flex-col overflow-hidden">
        <ScrollArea ref={scrollRef} className="flex-1 px-4 py-4">
          {isEmpty ? (
            <div className="flex h-full flex-col items-center justify-center gap-4">
              <EmptyState
                icon={MessageCircleQuestion}
                title="Ask anything about this catalog"
                description="Try one of the demo questions below, or ask your own — answers are grounded in the live lineage graph."
              />
              <SuggestedQuestions
                questions={DEMO_QUESTIONS}
                onSelect={sendMessage}
                disabled={sendChat.isPending}
                label="Try asking"
                className="max-w-md items-center text-center [&>div]:justify-center"
              />
            </div>
          ) : (
            <div className="flex flex-col gap-4">
              {messages.map((message) => (
                <ChatMessageBubble
                  key={message.id}
                  message={message}
                  userName={user?.full_name ?? user?.username ?? 'You'}
                  userColor={user?.avatar_color}
                />
              ))}
              {!sendChat.isPending && suggestedQuestions.length > 0 ? (
                <SuggestedQuestions
                  questions={suggestedQuestions}
                  onSelect={sendMessage}
                  disabled={sendChat.isPending}
                />
              ) : null}
            </div>
          )}
        </ScrollArea>

        <ChatComposer onSend={sendMessage} disabled={sendChat.isPending} />
      </Card>
    </div>
  );
}
