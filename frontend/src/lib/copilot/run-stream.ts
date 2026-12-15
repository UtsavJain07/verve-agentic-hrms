import { ResumableEventSource, type StreamState } from "@/lib/notifications/resumable-event-source";

import { isTerminalEvent, parseRunEvent, type RunEvent } from "./events";

/*
 * A run's events as they happen, read through this web app's proxy. The
 * source underneath keeps the connection alive: it reconnects with the last
 * event id it saw (Last-Event-ID), so the API sends only what came after,
 * backs off when the API struggles, and replaces a connection that has gone
 * quiet. The API ends the stream after the run's last event; this closes the
 * source there, so it does not reconnect to a run that has nothing more to say.
 */

/** The run's stream; `after` asks only for the events after that `seq`. */
export function runEventsUrl(runId: string, after = 0): string {
  const path = `/api/proxy/copilot/runs/${encodeURIComponent(runId)}/events`;
  return after > 0 ? `${path}?after=${after}` : path;
}

export interface RunStreamOptions {
  runId: string;
  /** Start after this event: the ones up to it are known already. */
  after?: number;
  /** Every event the page knows, in order, as soon as it arrives. */
  onEvent: (event: RunEvent) => void;
  onStateChange?: (state: StreamState) => void;
  /** The session is over (401). */
  onUnauthorized?: () => void;
  /** The run is not there, or not this person's to read (404). */
  onMissing?: () => void;
  fetch?: typeof fetch;
}

export interface RunStream {
  /** Stops reading for good. */
  close: () => void;
}

/** Opens a run's stream; it closes by itself after the run's last event, or on a 404. */
export function openRunStream({ runId, after = 0, onEvent, onStateChange, onUnauthorized, onMissing, fetch: send = fetch }: RunStreamOptions): RunStream {
  // The source retries any failure; a run that does not exist never will, so a 404 stops it.
  const fetchOnce: typeof fetch = async (input, init) => {
    const response = await send(input, init);
    if (response.status === 404) {
      source.close();
      onMissing?.();
    }
    return response;
  };

  const source: ResumableEventSource = new ResumableEventSource({
    url: runEventsUrl(runId, after),
    fetch: fetchOnce,
    onStateChange,
    onUnauthorized,
    onMessage: (message) => {
      const event = parseRunEvent(message);
      if (event === null) {
        return;
      }
      onEvent(event);
      if (isTerminalEvent(event)) {
        source.close();
      }
    },
  });
  source.start();
  return { close: () => source.close() };
}
