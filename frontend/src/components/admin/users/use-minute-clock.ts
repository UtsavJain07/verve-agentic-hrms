import { useSyncExternalStore } from "react";

/*
 * "5 minutes ago" needs the time, but reading the clock while rendering would
 * give a different answer on every render. This hook reads it to the minute
 * and re-renders when the minute changes.
 */

function subscribe(onTick: () => void): () => void {
  const timer = setInterval(onTick, 30_000);
  return () => clearInterval(timer);
}

function currentMinute(): number {
  return Math.floor(Date.now() / 60_000) * 60_000;
}

/** The current time, rounded down to the minute. */
export function useMinuteClock(): number {
  return useSyncExternalStore(subscribe, currentMinute, currentMinute);
}
