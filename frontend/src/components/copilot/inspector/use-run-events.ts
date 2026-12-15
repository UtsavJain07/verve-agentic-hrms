"use client";

import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/api/query-keys";
import type { RunEvent } from "@/lib/copilot/graph";
import { ResumableEventSource } from "@/lib/notifications/resumable-event-source";
import type { SseMessage } from "@/lib/notifications/sse-parser";
import { z } from "@/lib/zod";

/*
 * A run's events, as the Inspector reads them: every stored event from the
 * first, then live ones while the run goes on, from the run's resumable
 * stream. The events are the run's record (there is no second store of
 * steps), so the graph, the timeline and the replay are all worked out from
 * them.
 */

/** "loading" until the first answer, "live" while the run goes on, "done" once it ended or paused, "stopped" if the stream gave up. */
export type EventsState = "loading" | "live" | "reconnecting" | "done" | "stopped";

/** The stream ends after these; a run waiting for approval keeps it open. */
const TERMINAL: ReadonlySet<string> = new Set(["run.completed", "run.failed", "run.cancelled", "run.interrupted"]);

/* Only the envelope is checked: the API's schema types the rest, and the views read just the fields of types they know. */
const envelope = z.looseObject({ type: z.string(), seq: z.number().int().positive(), ts: z.string() });

/** One stream message as a run event, or null for anything else (a malformed line, a comment). */
export function parseRunEvent(message: SseMessage): RunEvent | null {
  let data: unknown;
  try {
    data = JSON.parse(message.data);
  } catch {
    return null;
  }
  const parsed = envelope.safeParse(data);
  return parsed.success && parsed.data.type === message.event ? (parsed.data as unknown as RunEvent) : null;
}

/** `events` with `event` in its place by number; a repeat (after a reconnect) changes nothing. */
function withEvent(events: RunEvent[], event: RunEvent): RunEvent[] {
  if (events.some((known) => known.seq === event.seq)) {
    return events;
  }
  const next = [...events, event];
  return events.length > 0 && events.at(-1)!.seq > event.seq ? next.sort((a, b) => a.seq - b.seq) : next;
}

export function runEventsUrl(runId: string): string {
  return `/api/proxy/copilot/runs/${encodeURIComponent(runId)}/events`;
}

/** The run's events in order, and how their stream stands. Mount it once per run (key the caller by run id). */
export function useRunEvents(runId: string): { events: RunEvent[]; state: EventsState } {
  const queryClient = useQueryClient();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [state, setState] = useState<EventsState>("loading");

  useEffect(() => {
    let ended = false;
    const source = new ResumableEventSource({
      url: runEventsUrl(runId),
      onMessage: (message) => {
        const event = parseRunEvent(message);
        if (event === null) {
          return;
        }
        setEvents((current) => withEvent(current, event));
        if (TERMINAL.has(event.type) || event.type === "approval.required") {
          // The header, the steps and the actions come from the run itself: read it again now it has moved on.
          void queryClient.invalidateQueries({ queryKey: queryKeys.copilot.run(runId) });
        }
        if (TERMINAL.has(event.type)) {
          ended = true;
          setState("done");
          source.close();
        }
      },
      onStateChange: (next) => {
        if (ended) {
          return;
        }
        if (next === "open") {
          setState("live");
        } else if (next === "waiting") {
          setState("reconnecting");
        } else if (next === "closed") {
          setState("stopped");
        }
      },
    });
    source.start();
    return () => {
      ended = true;
      source.close();
    };
  }, [runId, queryClient]);

  return { events, state };
}
