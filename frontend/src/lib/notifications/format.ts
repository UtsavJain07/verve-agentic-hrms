/*
 * "5 min ago": when a notification arrived, said the way people say it.
 */

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

const DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });

/** How long ago `instant` was, seen from `now` (both in the browser's own clock). */
export function formatRelativeTime(instant: string, now: number): string {
  const then = Date.parse(instant);
  if (Number.isNaN(then)) {
    return "";
  }
  const elapsed = Math.max(0, now - then);
  if (elapsed < MINUTE) {
    return "just now";
  }
  if (elapsed < HOUR) {
    return `${Math.floor(elapsed / MINUTE)} min ago`;
  }
  if (elapsed < DAY) {
    return `${Math.floor(elapsed / HOUR)} h ago`;
  }
  if (elapsed < 2 * DAY) {
    return "yesterday";
  }
  return DATE.format(then);
}
