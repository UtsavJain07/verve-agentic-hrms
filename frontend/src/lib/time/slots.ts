import type { Half } from "@/lib/api/types";

import { datesBetween, isWeekend } from "./calendar";

/*
 * Half-day slots, the unit leave is counted in, exactly as the API counts
 * them: slot = days since 2000-01-01 x 2, plus 1 for the second half. A
 * request from a start date and half to an end date and half takes the slots
 * [slot(start, startHalf), slot(end, endHalf) + 1). Working days skip
 * Saturdays, Sundays and the office's holidays.
 */

const SLOT_EPOCH_MS = Date.UTC(2000, 0, 1);
const DAY_MS = 86_400_000;

/** The second half of a working day starts after lunch, at 13:00 in the office. */
export const HALF_DAY_BOUNDARY_HOUR = 13;

/** The number of half-day slot `half` of `isoDate`. */
export function slot(isoDate: string, half: Half): number {
  const days = Math.round((Date.parse(`${isoDate}T00:00:00Z`) - SLOT_EPOCH_MS) / DAY_MS);
  return days * 2 + (half === "second" ? 1 : 0);
}

/** The date and half of slot `number`: the inverse of slot(). */
export function slotDay(number: number): { date: string; half: Half } {
  const days = Math.floor(number / 2);
  return {
    date: new Date(SLOT_EPOCH_MS + days * DAY_MS).toISOString().slice(0, 10),
    half: number % 2 === 0 ? "first" : "second",
  };
}

/** The half of the working day an office hour (0-23) falls in. */
export function halfOfHour(hour: number): Half {
  return hour < HALF_DAY_BOUNDARY_HOUR ? "first" : "second";
}

export interface LeaveSpan {
  start_date: string;
  start_half: Half;
  end_date: string;
  end_half: Half;
}

/** The half-open slot range [first, afterLast) of a span, or null when it ends before it starts. */
export function slotRange(span: LeaveSpan): [number, number] | null {
  const first = slot(span.start_date, span.start_half);
  const last = slot(span.end_date, span.end_half);
  return last < first ? null : [first, last + 1];
}

/** The working half-day slots of a span: weekends and the given holidays are skipped. */
export function workingSlots(span: LeaveSpan, holidays: ReadonlySet<string>): number[] {
  const range = slotRange(span);
  if (range === null) {
    return [];
  }
  const [first, afterLast] = range;
  const slots: number[] = [];
  for (const date of datesBetween(span.start_date, span.end_date)) {
    if (isWeekend(date) || holidays.has(date)) {
      continue;
    }
    for (const half of ["first", "second"] as const) {
      const number = slot(date, half);
      if (number >= first && number < afterLast) {
        slots.push(number);
      }
    }
  }
  return slots;
}

/** What the person can still do with one of their own requests. */
export type LeaveAction = "cancel" | "withdraw" | null;

/**
 * The one action that applies to a request right now, decided the way the
 * API decides it:
 *   - a pending request can be cancelled;
 *   - approved leave can be cancelled until its first working half-day begins;
 *   - once it has begun, the rest of it can be withdrawn, while a working
 *     half-day after the current one is left;
 *   - anything else (rejected, cancelled, or approved and used up) has none.
 * `now` is the current half-day slot in the person's office.
 */
export function leaveActionFor(
  request: LeaveSpan & { status: string },
  now: number,
  holidays: ReadonlySet<string>,
): LeaveAction {
  if (request.status === "pending") {
    return "cancel";
  }
  if (request.status !== "approved") {
    return null;
  }
  const range = slotRange(request);
  if (range === null) {
    return null;
  }
  const working = workingSlots(request, holidays);
  const started = working.some((number) => number <= now);
  if (!started) {
    return "cancel";
  }
  const lastSlot = range[1] - 1;
  return now < lastSlot && working.some((number) => number > now) ? "withdraw" : null;
}
