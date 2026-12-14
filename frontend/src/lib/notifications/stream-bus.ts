import { useEffect, useEffectEvent } from "react";

import type { KnowledgeProgress, PayrollProgress } from "./events";

/*
 * The stream's events other than notifications, for the pages that show
 * them. The live connection checks each event and publishes it here; a page
 * follows the events it cares about while it is mounted, such as a payroll
 * run following its own progress, or a new policy following its reading.
 * Notifications have the bell instead.
 */

/** Each event a page can follow, with its checked data. */
export interface StreamEvents {
  "payroll.progress": PayrollProgress;
  "knowledge.progress": KnowledgeProgress;
}

export type StreamEventName = keyof StreamEvents;

type Listener<Name extends StreamEventName> = (data: StreamEvents[Name]) => void;
type Listeners = { [Name in StreamEventName]: Set<Listener<Name>> };

const listeners: Listeners = { "payroll.progress": new Set(), "knowledge.progress": new Set() };

/** Calls `listener` with every `name` event from now on; returns the function that stops it. */
export function subscribe<Name extends StreamEventName>(name: Name, listener: Listener<Name>): () => void {
  const following: Listeners[Name] = listeners[name];
  following.add(listener);
  return () => {
    following.delete(listener);
  };
}

/** Hands `data` to everyone following `name` events. */
export function publish<Name extends StreamEventName>(name: Name, data: StreamEvents[Name]): void {
  // A copy: a listener may stop following, or start another, while the event is handed out.
  for (const listener of [...listeners[name]]) {
    try {
      listener(data);
    } catch (error) {
      // One page's mistake must not cut the stream off for the rest.
      console.error(error);
    }
  }
}

/** Calls `listener` with every `name` event while the component is mounted. */
export function useStreamEvent<Name extends StreamEventName>(name: Name, listener: Listener<Name>): void {
  const handle = useEffectEvent(listener);

  useEffect(() => subscribe(name, (data) => handle(data)), [name]);
}
