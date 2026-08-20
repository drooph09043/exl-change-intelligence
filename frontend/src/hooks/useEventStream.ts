/**
 * Live subscription to server-sent platform events.
 *
 * Holds one `EventSource` open for the whole session. When a schema change
 * lands on the server, the matching TanStack Query caches are invalidated so
 * every mounted view refetches, and the event's impact overlay is exposed for
 * the lineage canvas to repaint from directly.
 *
 * The overlay matters because the lineage graph materialises the *baseline*
 * schema version -- editing a draft never changes its topology. What changes is
 * which nodes are impacted and what the change scores, and both arrive on the
 * event itself, so the canvas can highlight immediately without waiting for a
 * refetch to land.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';

import { API_BASE_URL, getAuthToken } from '../lib/api';
import { queryKeys } from './queries';

/** Event names the server emits. */
export type PlatformEventType =
  | 'schema.draft_created'
  | 'schema.mutated'
  | 'schema.draft_published'
  | 'schema.draft_discarded';

export interface PlatformEvent {
  type: PlatformEventType;
  version: string;
  summary: string;
  table: string | null;
  column: string | null;
  baseline: string | null;
  impacted_node_ids: string[];
  impacted_count: number;
  risk_score: number | null;
  risk_level: string | null;
  occurred_at: string;
}

export interface EventStreamState {
  /** Whether the stream is currently open. */
  connected: boolean;
  /** The most recent event, or null before the first one arrives. */
  lastEvent: PlatformEvent | null;
  /** Node ids to highlight on the canvas, from the most recent mutation. */
  impactedNodeIds: string[];
  /** Clear the canvas highlight but keep the banner. */
  clearImpact: () => void;
  /**
   * Dismiss the whole notification: banner and canvas highlight together.
   *
   * Clearing only the highlight looked broken from any page without a graph --
   * the banner stayed put and nothing appeared to happen.
   */
  dismiss: () => void;
}

/** Base delay for reconnection, doubled on each consecutive failure. */
const RECONNECT_BASE_MS = 1_000;
const RECONNECT_MAX_MS = 30_000;

const EVENT_TYPES: PlatformEventType[] = [
  'schema.draft_created',
  'schema.mutated',
  'schema.draft_published',
  'schema.draft_discarded',
];

export function useEventStream(): EventStreamState {
  const queryClient = useQueryClient();
  const [connected, setConnected] = useState(false);
  const [lastEvent, setLastEvent] = useState<PlatformEvent | null>(null);
  const [impactedNodeIds, setImpactedNodeIds] = useState<string[]>([]);

  const sourceRef = useRef<EventSource | null>(null);
  const retryRef = useRef(0);
  const timerRef = useRef<number | null>(null);

  const clearImpact = useCallback(() => setImpactedNodeIds([]), []);
  const dismiss = useCallback(() => {
    setImpactedNodeIds([]);
    setLastEvent(null);
  }, []);

  const handleEvent = useCallback(
    (event: PlatformEvent) => {
      setLastEvent(event);
      if (event.type === 'schema.mutated') {
        setImpactedNodeIds(event.impacted_node_ids);
      }

      // The version list changes shape on every lifecycle event, and the
      // edited version's own content changes on a mutation. Diffs and change
      // reports are keyed by version pair, so invalidate their whole subtrees
      // rather than guessing which pair the user is looking at.
      void queryClient.invalidateQueries({ queryKey: queryKeys.schemaVersions });
      void queryClient.invalidateQueries({ queryKey: ['schema', 'version', event.version] });
      void queryClient.invalidateQueries({ queryKey: ['schema', 'diff'] });
      void queryClient.invalidateQueries({ queryKey: ['lineage'] });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard });
    },
    [queryClient],
  );

  useEffect(() => {
    let cancelled = false;

    const connect = () => {
      if (cancelled) return;
      const token = getAuthToken();
      if (!token) {
        // Not signed in yet. Retry rather than giving up, so the stream comes
        // up on its own straight after login.
        timerRef.current = window.setTimeout(connect, RECONNECT_BASE_MS);
        return;
      }

      // EventSource cannot set an Authorization header, so the token travels
      // as a query parameter -- the standard SSE workaround, matched by the
      // server route which validates it itself.
      const url = `${API_BASE_URL}/events?token=${encodeURIComponent(token)}`;
      const source = new EventSource(url);
      sourceRef.current = source;

      source.onopen = () => {
        if (cancelled) return;
        retryRef.current = 0;
        setConnected(true);
      };

      for (const type of EVENT_TYPES) {
        source.addEventListener(type, (message) => {
          if (cancelled) return;
          try {
            handleEvent(JSON.parse((message as MessageEvent).data) as PlatformEvent);
          } catch {
            // A frame we cannot parse is not worth tearing the stream down for.
          }
        });
      }

      source.onerror = () => {
        setConnected(false);
        source.close();
        sourceRef.current = null;
        if (cancelled) return;
        // EventSource reconnects on its own, but only for network drops -- an
        // expired token produces a hard error, so back off and retry with a
        // freshly read token instead.
        const delay = Math.min(
          RECONNECT_BASE_MS * 2 ** retryRef.current,
          RECONNECT_MAX_MS,
        );
        retryRef.current += 1;
        timerRef.current = window.setTimeout(connect, delay);
      };
    };

    connect();

    return () => {
      cancelled = true;
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      sourceRef.current?.close();
      sourceRef.current = null;
      setConnected(false);
    };
  }, [handleEvent]);

  return { connected, lastEvent, impactedNodeIds, clearImpact, dismiss };
}
