/**
 * App-wide provider for the server-sent event stream.
 *
 * `useEventStream` opens one `EventSource`, so it must be mounted exactly once
 * for the whole authenticated app rather than per view. This provider does that
 * and shares the result, letting the schema editor, the lineage canvas and the
 * top bar all read the same live state without opening competing connections.
 */

import { createContext, useContext, type ReactNode } from 'react';

import { useEventStream, type EventStreamState } from './useEventStream';

const LiveEventsContext = createContext<EventStreamState | null>(null);

export function LiveEventsProvider({ children }: { children: ReactNode }): JSX.Element {
  const stream = useEventStream();
  return <LiveEventsContext.Provider value={stream}>{children}</LiveEventsContext.Provider>;
}

/**
 * Read the live event stream.
 *
 * Returns an inert state outside the provider so a component can be rendered
 * in isolation (a test, a storybook) without needing the whole app shell.
 */
export function useLiveEvents(): EventStreamState {
  return (
    useContext(LiveEventsContext) ?? {
      connected: false,
      lastEvent: null,
      impactedNodeIds: [],
      clearImpact: () => undefined,
      dismiss: () => undefined,
    }
  );
}
