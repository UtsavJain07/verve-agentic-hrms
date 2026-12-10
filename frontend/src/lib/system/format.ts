/*
 * Formatting for status values. Dates use the Indian English locale, the
 * company's own; times are shown in the time zone the API reports.
 */

const LOCALE = "en-IN";

/** "2026-12-10" -> "Thursday, 10 December 2026". The value is a calendar date, so no time zone applies. */
export function formatCalendarDate(isoDate: string): string {
  const [year, month, day] = isoDate.split("-").map(Number);
  if (year === undefined || month === undefined || day === undefined || [year, month, day].some(Number.isNaN)) {
    return isoDate;
  }
  return new Intl.DateTimeFormat(LOCALE, {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, day)));
}

/**
 * An instant (an ISO timestamp or epoch milliseconds) as a wall-clock time,
 * "10:30:05 am": in `timeZone` when given, otherwise in the browser's zone.
 */
export function formatClockTime(timestamp: string | number, timeZone?: string): string {
  const instant = new Date(timestamp);
  if (Number.isNaN(instant.getTime())) {
    return String(timestamp);
  }
  try {
    return new Intl.DateTimeFormat(LOCALE, { timeStyle: "medium", timeZone }).format(instant);
  } catch {
    // An unknown time zone name: fall back to the browser's own.
    return new Intl.DateTimeFormat(LOCALE, { timeStyle: "medium" }).format(instant);
  }
}

/** 1.8 -> "1.8 ms", 23.4 -> "23 ms": one decimal only where it carries information. */
export function formatLatency(milliseconds: number): string {
  return `${milliseconds < 10 ? milliseconds.toFixed(1) : Math.round(milliseconds)} ms`;
}
