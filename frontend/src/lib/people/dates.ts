/*
 * Dates as people read them. The API sends calendar dates as "YYYY-MM-DD"
 * with no time zone; they are parsed and formatted in UTC so a date never
 * shifts by a day in a browser west or east of the server.
 *
 * "Today" comes from the API's clock (useApiClock in the browser, /meta on the
 * server), never from the browser's or the web server's: the two can be days
 * apart, or months on a stack frozen at its anchor date.
 */

const DAY_MS = 86_400_000;

function utcDay(isoDate: string): number {
  return Date.parse(`${isoDate.slice(0, 10)}T00:00:00Z`);
}

const LONG_DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const SHORT_DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

/** "4 Mar 2024". */
export function formatDate(isoDate: string): string {
  return LONG_DATE.format(utcDay(isoDate));
}

/** "4 Mar". */
export function formatShortDate(isoDate: string): string {
  return SHORT_DATE.format(utcDay(isoDate));
}

/** Whole days from `from` to `to` (both "YYYY-MM-DD"); negative when `to` is earlier. */
export function daysBetween(from: string, to: string): number {
  return Math.round((utcDay(to) - utcDay(from)) / DAY_MS);
}

/** "today", "yesterday", "5 days ago": how long ago `isoDate` was, seen from `today`. */
export function daysAgo(isoDate: string, today: string): string {
  const days = daysBetween(isoDate, today);
  if (days <= 0) {
    return days === 0 ? "today" : `in ${-days} day${days === -1 ? "" : "s"}`;
  }
  return days === 1 ? "yesterday" : `${days} days ago`;
}

/** Whole calendar months from `from` to `to`: 10 Jan to 9 Mar is one month, to 10 Mar two. */
export function wholeMonthsBetween(from: string, to: string): number {
  const start = new Date(utcDay(from));
  const end = new Date(utcDay(to));
  const months = (end.getUTCFullYear() - start.getUTCFullYear()) * 12 + (end.getUTCMonth() - start.getUTCMonth());
  return end.getUTCDate() < start.getUTCDate() ? months - 1 : months;
}

/** Tenure in whole years and months: "2 yrs 3 mos", "5 mos", "Less than a month". */
export function tenure(joinDate: string, today: string): string {
  const months = wholeMonthsBetween(joinDate, today);
  if (months < 1) {
    return "Less than a month";
  }
  const years = Math.floor(months / 12);
  const rest = months % 12;
  const parts = [years > 0 ? `${years} yr${years === 1 ? "" : "s"}` : "", rest > 0 ? `${rest} mo${rest === 1 ? "" : "s"}` : ""];
  return parts.filter(Boolean).join(" ");
}

/**
 * The UTC date of `now` as "YYYY-MM-DD"; by default the browser's own date,
 * which only stands in for wording when the API's clock cannot be read.
 */
export function todayIso(now: number = Date.now()): string {
  return new Date(now).toISOString().slice(0, 10);
}

/** The calendar date of `date` in the browser's own time zone as "YYYY-MM-DD". */
export function localDateIso(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}
