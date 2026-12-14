/*
 * Dates as the knowledge pages write them: "1 April 2026" in full, as a
 * policy's effective date is written in the policy itself. The API sends
 * calendar dates as "YYYY-MM-DD" with no time zone; they are read and
 * written in UTC so a date never shifts by a day in the browser. "Today" is
 * always the API's (useApiClock), never the browser's.
 */

const FULL = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const DAY_AND_MONTH = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", timeZone: "UTC" });

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function utcDay(isoDate: string): number {
  return Date.parse(`${isoDate.slice(0, 10)}T00:00:00Z`);
}

/** Whether `value` is a calendar date the API would accept ("2026-04-01"). */
export function isIsoDate(value: string): boolean {
  return ISO_DATE.test(value) && !Number.isNaN(utcDay(value)) && new Date(utcDay(value)).toISOString().startsWith(value);
}

/** "1 April 2026". */
export function formatLongDate(isoDate: string): string {
  return FULL.format(utcDay(isoDate));
}

/** "1 November" when `isoDate` falls in the same year as `today`, else "1 November 2027". */
export function formatDateFrom(isoDate: string, today: string): string {
  return isoDate.slice(0, 4) === today.slice(0, 4) ? DAY_AND_MONTH.format(utcDay(isoDate)) : formatLongDate(isoDate);
}

/** "12 Dec 2026, 14:05" in the company's time zone, for when something happened. */
export function formatMoment(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone }).format(
    new Date(iso),
  );
}
