/*
 * Times on posts, as people read them. The API sends timestamps in UTC;
 * they are shown in the reader's own time zone, which the composer names
 * when it asks for a time.
 */

const WHEN = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

/** "10 Dec 2026, 09:30", in the reader's time zone. */
export function formatPostTime(iso: string): string {
  return WHEN.format(new Date(iso));
}

/** The reader's time zone as the browser names it, such as "Asia/Kolkata". */
export function readerTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** "10 Dec": the day a post went out, in `timeZone` (the company's, where the server draws it). */
export function formatPostDay(iso: string, timeZone = "UTC"): string {
  return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone }).format(new Date(iso));
}
