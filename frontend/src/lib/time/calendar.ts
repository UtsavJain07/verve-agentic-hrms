/*
 * Calendar arithmetic on "YYYY-MM-DD" strings, the way the API sends dates.
 * Every calculation runs in UTC, so a date never shifts by a day in a browser
 * east or west of the office; no date library is needed for this little.
 */

const DAY_MS = 86_400_000;

/** Midnight UTC of `isoDate`, in milliseconds. */
function utcMs(isoDate: string): number {
  return Date.parse(`${isoDate.slice(0, 10)}T00:00:00Z`);
}

function fromUtcMs(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/** The date `days` days after `isoDate` (before it when negative). */
export function addDays(isoDate: string, days: number): string {
  return fromUtcMs(utcMs(isoDate) + days * DAY_MS);
}

/** Day of the week with Monday as 0 and Sunday as 6, as the API counts. */
export function weekdayIndex(isoDate: string): number {
  return (new Date(utcMs(isoDate)).getUTCDay() + 6) % 7;
}

/** Saturday or Sunday: never a working day. */
export function isWeekend(isoDate: string): boolean {
  return weekdayIndex(isoDate) >= 5;
}

/** Every date from `start` to `end`, both included; empty when `end` comes first. */
export function datesBetween(start: string, end: string): string[] {
  const dates: string[] = [];
  for (let day = utcMs(start); day <= utcMs(end); day += DAY_MS) {
    dates.push(fromUtcMs(day));
  }
  return dates;
}

/** The first day of the month `isoDate` falls in. */
export function monthStart(isoDate: string): string {
  return `${isoDate.slice(0, 7)}-01`;
}

/** The last day of the month `isoDate` falls in. */
export function monthEnd(isoDate: string): string {
  const date = new Date(utcMs(monthStart(isoDate)));
  return fromUtcMs(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0));
}

/** The first day of the month `months` months after the month of `isoDate`. */
export function addMonths(isoDate: string, months: number): string {
  const date = new Date(utcMs(monthStart(isoDate)));
  return fromUtcMs(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + months, 1));
}

/** "2026-12" from any date of that month, for addresses such as ?month=2026-12. */
export function monthKey(isoDate: string): string {
  return isoDate.slice(0, 7);
}

/** The first day of the month a "YYYY-MM" key names, or null when it is not one. */
export function parseMonthKey(key: string | null | undefined): string | null {
  if (!key || !/^\d{4}-(0[1-9]|1[0-2])$/.test(key)) {
    return null;
  }
  return `${key}-01`;
}

/** A plain "YYYY-MM-DD" check for dates that arrive in an address. */
export function isIsoDate(value: string | null | undefined): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(utcMs(value)) && fromUtcMs(utcMs(value)) === value;
}

/**
 * The month as weeks from Monday to Sunday, for calendar grids: each week has
 * seven places, and the places before the 1st and after the last day are null.
 */
export function monthWeeks(isoDate: string): (string | null)[][] {
  const first = monthStart(isoDate);
  const days = datesBetween(first, monthEnd(isoDate));
  const places: (string | null)[] = [...Array<null>(weekdayIndex(first)).fill(null), ...days];
  while (places.length % 7 !== 0) {
    places.push(null);
  }
  const weeks: (string | null)[][] = [];
  for (let index = 0; index < places.length; index += 7) {
    weeks.push(places.slice(index, index + 7));
  }
  return weeks;
}

/** Monday to Sunday, short and long, for the column headers of calendar grids. */
export const WEEKDAYS: ReadonlyArray<{ short: string; long: string }> = [
  { short: "Mon", long: "Monday" },
  { short: "Tue", long: "Tuesday" },
  { short: "Wed", long: "Wednesday" },
  { short: "Thu", long: "Thursday" },
  { short: "Fri", long: "Friday" },
  { short: "Sat", long: "Saturday" },
  { short: "Sun", long: "Sunday" },
];

const MONTH = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
const LONG_DAY = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const SHORT_DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

/** "December 2026". */
export function formatMonth(isoDate: string): string {
  return MONTH.format(utcMs(isoDate));
}

/** "Thursday 10 December 2026": the name a calendar day is read out by. */
export function formatDayLong(isoDate: string): string {
  return LONG_DAY.format(utcMs(isoDate)).replace(",", "");
}

/** "Thu 10 Dec". */
export function formatDayShort(isoDate: string): string {
  return SHORT_DAY.format(utcMs(isoDate)).replace(",", "");
}

/** The day of the month as a number, for the face of a calendar tile. */
export function dayOfMonth(isoDate: string): number {
  return Number(isoDate.slice(8, 10));
}

/** The calendar year of a date. */
export function yearOf(isoDate: string): number {
  return Number(isoDate.slice(0, 4));
}

/**
 * Today's date and hour in `timeZone`, from an instant the API gave
 * ("2026-12-10T04:30:05Z"): the office's wall clock, whatever the browser's
 * own time zone is.
 */
export function wallClock(instant: string | number, timeZone: string): { date: string; hour: number; minute: number } {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(instant));
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? "00";
  return {
    date: `${part("year")}-${part("month")}-${part("day")}`,
    hour: Number(part("hour")),
    minute: Number(part("minute")),
  };
}
