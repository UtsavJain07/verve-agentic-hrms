import { PREVIEW_FLAG_TEXT } from "@/lib/time/leave";

import type { ActionStatus, Risk, RunOutcome } from "./events";

/*
 * Words for what Vera does: its tools, the risk of a proposed change, where
 * a change or a run stands, and how long the wait in the queue is.
 */

/** What each tool does, as its chip says it. */
const TOOL_LABELS: Record<string, string> = {
  find_people: "Searched the directory",
  get_person: "Looked up a person",
  list_team: "Listed a team",
  list_departments: "Listed departments",
  list_my_goals: "Read your goals",
  list_reviews: "Read reviews",
  list_my_onboarding_tasks: "Read your onboarding tasks",
  list_announcements: "Read announcements",
  get_leave_balances: "Checked leave balances",
  list_leave_types: "Listed leave types",
  who_is_out: "Checked who is out",
  team_calendar: "Read the team calendar",
  list_my_leave_requests: "Read your leave requests",
  get_leave_request: "Looked up a leave request",
  preview_leave: "Worked out a leave request",
  request_leave: "Prepared a leave request",
  cancel_leave_request: "Prepared a cancellation",
  get_attendance_month: "Read attendance",
  list_holidays: "Listed holidays",
  team_board: "Read the team board",
  request_regularisation: "Prepared an attendance correction",
  list_my_approvals: "Read your approvals",
  get_impact_brief: "Read an impact brief",
  decide_approval: "Prepared a decision",
  list_my_payslips: "Listed your payslips",
  explain_payslip: "Read your payslip",
  list_requisitions: "Listed job openings",
  get_pipeline: "Read a hiring pipeline",
  list_my_interviews: "Read your interviews",
  search_policies: "Searched the policies",
  list_screenings: "Read a screening ranking",
  get_screening: "Read a screening scorecard",
  ask_data: "Asked the analytics views",
  get_dashboard: "Read a dashboard",
};

/** "team_out" → "Team out": a code in words, its first letter capital. */
function wordsOf(code: string): string {
  const words = code.replace(/_/g, " ").trim();
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

/** "explain_payslip" → "Read your payslip"; a tool this version does not know reads as its name in words. */
export function toolLabel(tool: string): string {
  return TOOL_LABELS[tool] ?? (wordsOf(tool) || "A tool");
}

/** A preview's flag in plain words: the leave preview's own wording when it is one of its flags, else the words given. */
export function flagText(flag: string): string {
  if (Object.hasOwn(PREVIEW_FLAG_TEXT, flag)) {
    return PREVIEW_FLAG_TEXT[flag as keyof typeof PREVIEW_FLAG_TEXT];
  }
  return /\s/.test(flag.trim()) ? flag.trim() : wordsOf(flag);
}

/** Each risk in words, with the tone its chip takes: jade, amber, vermilion. */
export const RISK_LOOK: Record<Risk, { text: string; tone: "success" | "warning" | "danger" }> = {
  low: { text: "Low risk", tone: "success" },
  medium: { text: "Medium risk", tone: "warning" },
  high: { text: "High risk", tone: "danger" },
};

/** Where a proposed change stands, as its section says it. */
export const ACTION_STATUS_TEXT: Record<ActionStatus, string> = {
  proposed: "Waiting for your decision",
  approved: "Approved",
  rejected: "Rejected: nothing was changed",
  expired: "Expired: nothing was changed",
  cancelled: "Cancelled: nothing was changed",
  executed: "Done",
  failed: "Approved, but it could not be done",
};

/** How a run ended, for an earlier turn of the conversation. */
export const OUTCOME_TEXT: Record<RunOutcome, string> = {
  answered: "Answered",
  executed: "Done",
  rejected: "Nothing submitted",
  partial: "Partial answer",
  degraded: "Vera was paused",
  refused: "Declined",
  expired: "Proposal expired",
};

/** "45 seconds", "3 minutes": a wait in plain words. */
export function waitText(seconds: number): string {
  if (seconds < 90) {
    const whole = Math.max(1, Math.round(seconds));
    return `${whole} ${whole === 1 ? "second" : "seconds"}`;
  }
  return `${Math.ceil(seconds / 60)} minutes`;
}

/** "You are number 2 in line; about 20 seconds." `position` is the run's place in the queue, from 1. */
export function queueText(position: number, waitSeconds: number): string {
  const place = position <= 1 ? "You are next in line" : `You are number ${position} in line`;
  return waitSeconds > 0 ? `${place}; about ${waitText(waitSeconds)}.` : `${place}.`;
}

const MOMENT = new Map<string, Intl.DateTimeFormat>();

/**
 * "Tue 27 Oct, 09:30": a moment, such as when a proposal stops waiting or a
 * conversation last changed, in `timeZone` (the browser's when left out).
 * Always the date and time, never "in 5 minutes": the demo's clock stands
 * still while the browser's moves on.
 */
export function momentText(instant: string, timeZone?: string): string {
  const key = timeZone ?? "local";
  let format = MOMENT.get(key);
  if (!format) {
    format = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone });
    MOMENT.set(key, format);
  }
  const time = Date.parse(instant);
  return Number.isNaN(time) ? instant : format.format(time);
}
