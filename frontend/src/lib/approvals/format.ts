import type { Approval, ApprovalStatus } from "@/lib/api/types";
import { formatDayShort } from "@/lib/time/calendar";
import { formatDays, formatSpan } from "@/lib/time/leave";

import { bankChangeSubject, payrollRunSubject } from "./subjects";

/*
 * How an approval reads: what it is about, and how soon it is due.
 */

/** The parts of an approval that say what it is about: one subject is set, by its type. */
export type ApprovalSubjects = Pick<Approval, "leave" | "regularisation" | "payroll_run" | "bank_change">;

/**
 * "Casual leave, Fri 11 Dec to Mon 14 Dec (2 days)", "Attendance correction
 * for Wed 2 Dec", "Payroll for October 2026" or "New bank account XXXXXXXX4321".
 */
export function subjectOf(approval: ApprovalSubjects): string {
  if (approval.payroll_run) {
    return payrollRunSubject(approval.payroll_run);
  }
  if (approval.bank_change) {
    return bankChangeSubject({ accountMasked: approval.bank_change.account_masked });
  }
  if (approval.leave) {
    const { leave } = approval;
    return `${leave.leave_type_name}, ${formatSpan(leave)} (${formatDays(leave.days)})`;
  }
  if (approval.regularisation) {
    const { regularisation } = approval;
    return `Attendance correction for ${formatDayShort(regularisation.work_date)}, ${regularisation.check_in} to ${regularisation.check_out}${regularisation.mode === "wfh" ? " from home" : ""}`;
  }
  return "A request";
}

/** The requester's reason; a payroll run has none (its brief says what it is). */
export function reasonOf(approval: ApprovalSubjects): string | null {
  return approval.leave?.reason ?? approval.regularisation?.reason ?? approval.bank_change?.reason ?? null;
}

const HOUR = 3_600_000;

/** "Overdue", "Due in 5 h", "Due in 2 days": how soon a decision is due. */
export function dueText(dueAt: string, now: number): { text: string; overdue: boolean } {
  const left = Date.parse(dueAt) - now;
  if (left <= 0) {
    return { text: "Overdue", overdue: true };
  }
  if (left < 24 * HOUR) {
    return { text: `Due in ${Math.max(1, Math.round(left / HOUR))} h`, overdue: false };
  }
  const days = Math.round(left / (24 * HOUR));
  return { text: `Due in ${days} ${days === 1 ? "day" : "days"}`, overdue: false };
}

export const APPROVAL_STATUS_LABELS: Record<ApprovalStatus, string> = {
  pending: "Waiting",
  approved: "Approved",
  rejected: "Rejected",
  cancelled: "Withdrawn",
  expired: "Expired",
};

export const APPROVAL_STATUS_TONES: Record<ApprovalStatus, "warning" | "success" | "danger" | "neutral"> = {
  pending: "warning",
  approved: "success",
  rejected: "danger",
  cancelled: "neutral",
  expired: "neutral",
};
