import { daysBetween, formatDate } from "@/lib/people/dates";

import { companyDateOf, type CompanyDay } from "./pipeline";
import type { Tone } from "./stages";
import type { JobSummary, RequisitionStatus } from "./types";

/*
 * A job opening (a requisition) in words: its status, where it stands on the
 * way from draft to closed, and how long it has been open. A job goes draft →
 * waiting for approval → open → closed; "on hold" pauses an open job, so the
 * stepper shows it at Open with a badge beside it.
 */

export const REQUISITION_STATUS: Record<RequisitionStatus, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "neutral" },
  pending_approval: { label: "Waiting for approval", tone: "warning" },
  open: { label: "Open", tone: "success" },
  on_hold: { label: "On hold", tone: "warning" },
  closed: { label: "Closed", tone: "neutral" },
};

/** The statuses in the order a job moves through them, as the status filter lists them. */
export const REQUISITION_STATUSES: readonly RequisitionStatus[] = ["draft", "pending_approval", "open", "on_hold", "closed"];

export interface RequisitionStep {
  id: Exclude<RequisitionStatus, "on_hold">;
  label: string;
}

/** The four steps the stepper shows, first to last. */
export const REQUISITION_STEPS: readonly RequisitionStep[] = [
  { id: "draft", label: "Draft" },
  { id: "pending_approval", label: "Pending approval" },
  { id: "open", label: "Open" },
  { id: "closed", label: "Closed" },
];

/** Where the stepper stands for `status`: on hold is shown at Open, and a closed job has finished its last step. */
export function requisitionStep(status: RequisitionStatus): { current: RequisitionStep["id"]; complete: boolean; onHold: boolean } {
  return {
    current: status === "on_hold" ? "open" : status,
    complete: status === "closed",
    onHold: status === "on_hold",
  };
}

/** Whether the job has a board: once approved it has, and keeps it when closed. Drafts and jobs waiting for approval have none yet. */
export function hasPipeline(status: RequisitionStatus): boolean {
  return status === "open" || status === "on_hold" || status === "closed";
}

/** Whole days the job has been open (until it closed), in company dates; null while it has never opened. */
export function daysOpen(job: Pick<JobSummary, "openedAt" | "closedAt" | "status">, day: CompanyDay): number | null {
  if (job.openedAt === null) {
    return null;
  }
  const opened = companyDateOf(job.openedAt, day.timeZone);
  const until = job.status === "closed" && job.closedAt !== null ? companyDateOf(job.closedAt, day.timeZone) : day.today;
  return Math.max(0, daysBetween(opened, until));
}

/** How long the job has been open, as its card says it: "Opened today", "Open 12 days", "Was open 30 days", "Opened 20 Nov 2026" (closed, on the list), or why it is not open yet. */
export function openForText(job: Pick<JobSummary, "openedAt" | "closedAt" | "status">, day: CompanyDay): string {
  if (job.status === "closed" && job.closedAt === null && job.openedAt !== null) {
    // The jobs list does not say when a job closed, only when it opened.
    return `Opened ${formatDate(companyDateOf(job.openedAt, day.timeZone))}`;
  }
  const days = daysOpen(job, day);
  if (days === null) {
    return job.status === "pending_approval" ? "Not open until approved" : "Not open yet";
  }
  const span = days === 1 ? "1 day" : `${days} days`;
  if (job.status === "closed") {
    return `Was open ${span}`;
  }
  return days === 0 ? "Opened today" : `Open ${span}`;
}

/** "1 of 2 hired". */
export function hiredText(job: Pick<JobSummary, "hired" | "openings">): string {
  return `${job.hired} of ${job.openings} hired`;
}
