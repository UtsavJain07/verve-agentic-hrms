import type { AttendanceDay, AttendanceStatus } from "@/lib/api/types";

import { addDays } from "./calendar";

/*
 * How attendance reads on screen. Every status has a word and a one-letter
 * mark besides its colour, so the heatmap never relies on colour alone.
 */

/** A day the API has nothing to say about yet: still to come, or before joining. */
export type DayStatus = AttendanceStatus | "none";

export interface StatusLook {
  label: string;
  /** The mark on the day's tile. */
  mark: string;
  /** Classes for the tile: a tint of the status colour, and a border in it. */
  tile: string;
}

// Full class strings, so Tailwind finds them when it scans the source.
export const STATUS_LOOK: Record<DayStatus, StatusLook> = {
  present: { label: "Present", mark: "P", tile: "bg-jade/25 border-jade/70" },
  wfh: { label: "Worked from home", mark: "H", tile: "bg-dept-4/25 border-dept-4/70" },
  half_day: { label: "Half day", mark: "½", tile: "bg-marigold/25 border-marigold/70" },
  absent: { label: "Absent", mark: "A", tile: "bg-vermilion/20 border-vermilion/70" },
  on_leave: { label: "On leave", mark: "L", tile: "bg-terracotta/25 border-terracotta/70" },
  holiday: { label: "Holiday", mark: "★", tile: "bg-dept-7/25 border-dept-7/70" },
  weekend: { label: "Weekend", mark: "·", tile: "bg-surface-3 border-grout" },
  needs_regularisation: { label: "Needs a correction", mark: "!", tile: "bg-vermilion/10 border-vermilion border-dashed" },
  none: { label: "No record yet", mark: "", tile: "bg-surface-2 border-grout" },
};

/** The order the legend lists the statuses in. */
export const LEGEND_ORDER: readonly DayStatus[] = [
  "present",
  "wfh",
  "half_day",
  "on_leave",
  "holiday",
  "absent",
  "needs_regularisation",
  "weekend",
];

export function statusOf(day: Pick<AttendanceDay, "status">): DayStatus {
  return day.status ?? "none";
}

/** A full working day, for the ring on the clock card. */
export const WORKDAY_MINUTES = 8 * 60;

/**
 * Minutes worked on a day: the recorded total once clocked out, the time
 * since clocking in while still in, and nothing before that.
 */
export function workedMinutes(day: Pick<AttendanceDay, "check_in" | "check_out" | "minutes"> | null, now: number): number {
  if (!day?.check_in) {
    return 0;
  }
  if (typeof day.minutes === "number") {
    return day.minutes;
  }
  const until = day.check_out ? Date.parse(day.check_out) : now;
  return Math.max(0, Math.floor((until - Date.parse(day.check_in)) / 60_000));
}

/** "7 h 5 min", "45 min", "8 h". */
export function formatDuration(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) {
    return `${rest} min`;
  }
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/** "09:12": the wall-clock time of an instant in the office's time zone. */
export function formatClock(instant: string, timeZone: string): string {
  try {
    return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone }).format(new Date(instant));
  } catch {
    return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(instant));
  }
}

/** Is the person clocked in right now (in, and not out yet)? */
export function isClockedIn(day: Pick<AttendanceDay, "check_in" | "check_out"> | null): boolean {
  return Boolean(day?.check_in && !day.check_out);
}

/** How far back a correction can go, as the API allows. */
export const REGULARISATION_WINDOW_DAYS = 60;

/**
 * Whether a day can get a correction request: it has begun, it is within the
 * window, and it is a working day that is not covered by leave.
 */
export function canRegularise(day: Pick<AttendanceDay, "date" | "status">, today: string): boolean {
  if (day.date > today || day.date < addDays(today, -REGULARISATION_WINDOW_DAYS)) {
    return false;
  }
  return day.status !== "weekend" && day.status !== "holiday" && day.status !== "on_leave";
}

export interface RegularisationInput {
  checkIn: string;
  checkOut: string;
  reason: string;
}

export type RegularisationErrors = Partial<Record<keyof RegularisationInput, string>>;

const LOCAL_TIME = /^([01]\d|2[0-3]):[0-5]\d$/;

/** The checks the API makes on a correction, run first in the browser for instant feedback. */
export function validateRegularisation(input: RegularisationInput): RegularisationErrors {
  const errors: RegularisationErrors = {};
  if (!LOCAL_TIME.test(input.checkIn)) {
    errors.checkIn = "Enter the time you clocked in, such as 09:30.";
  }
  if (!LOCAL_TIME.test(input.checkOut)) {
    errors.checkOut = "Enter the time you clocked out, such as 18:00.";
  } else if (!errors.checkIn && input.checkOut <= input.checkIn) {
    errors.checkOut = "Clocking out must come after clocking in.";
  }
  const reason = input.reason.trim();
  if (reason.length < 3) {
    errors.reason = "Say in a few words why the record is wrong.";
  } else if (reason.length > 500) {
    errors.reason = "Keep the reason under 500 characters.";
  }
  return errors;
}
