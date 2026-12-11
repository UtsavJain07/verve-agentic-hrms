import type { Half, ImpactFlag, LeaveRange, PreviewFlag, RequestStatus } from "@/lib/api/types";

import { formatDayShort } from "./calendar";

/*
 * How leave reads on screen: day counts, date spans with their halves, and
 * the preview's flags in plain words.
 */

/** "1 day", "2.5 days": the API sends day counts as decimal strings. */
export function formatDays(days: string | number): string {
  const value = Number(days);
  const shown = Number.isInteger(value) ? String(value) : value.toFixed(1);
  return `${shown} ${value === 1 ? "day" : "days"}`;
}

/** A day count as a short number, "2" or "1.5". */
export function formatDayCount(days: string | number): string {
  const value = Number(days);
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function halfNote(half: Half, end: "start" | "end"): string {
  if (end === "start") {
    return half === "second" ? " (afternoon)" : "";
  }
  return half === "first" ? " (morning)" : "";
}

/** "Fri 11 Dec to Mon 14 Dec", "Fri 11 Dec (morning)": a request's dates as people say them. */
export function formatSpan(span: { start_date: string; end_date: string; start_half: Half; end_half: Half }): string {
  if (span.start_date === span.end_date) {
    if (span.start_half === span.end_half) {
      return `${formatDayShort(span.start_date)} (${span.start_half === "first" ? "morning" : "afternoon"})`;
    }
    return formatDayShort(span.start_date);
  }
  return `${formatDayShort(span.start_date)}${halfNote(span.start_half, "start")} to ${formatDayShort(span.end_date)}${halfNote(span.end_half, "end")}`;
}

export const REQUEST_STATUS_LABELS: Record<RequestStatus, string> = {
  pending: "Waiting for approval",
  approved: "Approved",
  rejected: "Declined",
  cancelled: "Cancelled",
};

export const REQUEST_STATUS_TONES: Record<RequestStatus, "warning" | "success" | "danger" | "neutral"> = {
  pending: "warning",
  approved: "success",
  rejected: "danger",
  cancelled: "neutral",
};

/** Preview flags that stop a request from being sent. */
export const BLOCKING_FLAGS: ReadonlySet<PreviewFlag> = new Set([
  "half_day_not_allowed",
  "no_working_days",
  "overlaps_own",
  "insufficient_balance",
  "type_inactive",
  "out_of_range",
]);

/** Each preview flag in plain words. */
export const PREVIEW_FLAG_TEXT: Record<PreviewFlag, string> = {
  half_day_not_allowed: "This leave type is taken in whole days only.",
  no_working_days: "These dates hold no working day: they are weekends or holidays.",
  overlaps_own: "You already have leave on some of these days.",
  insufficient_balance: "Your balance, less requests still waiting, does not cover these days.",
  type_inactive: "This leave type is no longer offered.",
  out_of_range: "These dates are too far back, too far ahead, or outside your employment.",
  over_max_consecutive: "This is longer than the type allows in one go; your approver will see it.",
  document_needed: "A supporting document will be needed for this many days.",
  negative_balance: "This takes your balance below zero, which this type allows.",
  starts_in_past: "This starts in the past: it is recorded after the fact.",
};

/** The impact brief's flags, as the approver reads them. */
export const IMPACT_FLAG_TEXT: Record<ImpactFlag, string> = {
  over_max_consecutive: "Longer than the type allows in one go",
  document_needed: "Needs a supporting document",
  negative_balance: "Takes the balance below zero",
};

/** The preview's blocking flags first, then its warnings, each in words. */
export function splitFlags(flags: readonly PreviewFlag[]): { blocking: PreviewFlag[]; warnings: PreviewFlag[] } {
  return {
    blocking: flags.filter((flag) => BLOCKING_FLAGS.has(flag)),
    warnings: flags.filter((flag) => !BLOCKING_FLAGS.has(flag)),
  };
}

/* The apply form ------------------------------------------------------------ */

/** How a one-day request is taken: the whole day, or one half of it. */
export type DayPart = "full" | "first" | "second";

export interface ApplyForm {
  leaveTypeId: string;
  /** The first date picked; null until one is. */
  start: string | null;
  /** The last date; null for a one-day request. */
  end: string | null;
  /** For a one-day request: the whole day or one half. */
  dayPart: DayPart;
  /** For longer requests: start after lunch on the first day. */
  startAfternoon: boolean;
  /** For longer requests: end at lunch on the last day. */
  endMorning: boolean;
  reason: string;
}

export type ApplyAction =
  | { type: "chooseType"; leaveTypeId: string }
  | { type: "pickDate"; date: string }
  | { type: "setDayPart"; dayPart: DayPart }
  | { type: "setStartAfternoon"; value: boolean }
  | { type: "setEndMorning"; value: boolean }
  | { type: "setReason"; reason: string }
  | { type: "clearDates" };

export function emptyApplyForm(leaveTypeId = ""): ApplyForm {
  return { leaveTypeId, start: null, end: null, dayPart: "full", startAfternoon: false, endMorning: false, reason: "" };
}

/**
 * The apply form's state changes. Picking dates works like any range
 * picker: the first pick starts a range, the second ends it (or starts over
 * when it comes before the start), and a third pick starts a new range.
 */
export function applyFormReducer(state: ApplyForm, action: ApplyAction): ApplyForm {
  switch (action.type) {
    case "chooseType":
      return { ...state, leaveTypeId: action.leaveTypeId };
    case "pickDate": {
      const { date } = action;
      if (state.start === null || state.end !== null || date < state.start) {
        return { ...state, start: date, end: null, dayPart: "full", startAfternoon: false, endMorning: false };
      }
      // Picking the start again keeps a one-day request.
      return date === state.start ? state : { ...state, end: date };
    }
    case "setDayPart":
      return { ...state, dayPart: action.dayPart };
    case "setStartAfternoon":
      return { ...state, startAfternoon: action.value };
    case "setEndMorning":
      return { ...state, endMorning: action.value };
    case "setReason":
      return { ...state, reason: action.reason };
    case "clearDates":
      return { ...state, start: null, end: null, dayPart: "full", startAfternoon: false, endMorning: false };
  }
}

/** The range the form describes, as the preview and the application take it; null until it has a type and a date. */
export function toLeaveRange(form: ApplyForm): LeaveRange | null {
  if (!form.leaveTypeId || form.start === null) {
    return null;
  }
  const end = form.end ?? form.start;
  if (end === form.start) {
    const halves: Record<DayPart, [Half, Half]> = { full: ["first", "second"], first: ["first", "first"], second: ["second", "second"] };
    const [startHalf, endHalf] = halves[form.dayPart];
    return { leave_type_id: form.leaveTypeId, start_date: form.start, end_date: end, start_half: startHalf, end_half: endHalf };
  }
  return {
    leave_type_id: form.leaveTypeId,
    start_date: form.start,
    end_date: end,
    start_half: form.startAfternoon ? "second" : "first",
    end_half: form.endMorning ? "first" : "second",
  };
}

/** Whether `date` is inside the picked range, for highlighting it. */
export function inPickedRange(form: Pick<ApplyForm, "start" | "end">, date: string): boolean {
  if (form.start === null) {
    return false;
  }
  return date >= form.start && date <= (form.end ?? form.start);
}

/** The reason's length limits, as the API checks them. */
export const REASON_MIN = 3;
export const REASON_MAX = 500;

export function reasonProblem(reason: string): string | null {
  const length = reason.trim().length;
  if (length < REASON_MIN) {
    return "Add a short reason for your approver.";
  }
  return length > REASON_MAX ? `Keep the reason under ${REASON_MAX} characters.` : null;
}
