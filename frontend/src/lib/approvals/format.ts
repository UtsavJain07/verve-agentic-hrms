import type { Approval, ApprovalStatus } from "@/lib/api/types";
import { formatDayShort } from "@/lib/time/calendar";
import { formatDays, formatSpan } from "@/lib/time/leave";

/*
 * How an approval reads: what it is about, and how soon it is due.
 */

/** "Casual leave, Fri 11 Dec to Mon 14 Dec (2 days)" or "Attendance correction for Wed 2 Dec". */
export function subjectOf(approval: Pick<Approval, "leave" | "regularisation">): string {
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

/** The requester's reason. */
export function reasonOf(approval: Pick<Approval, "leave" | "regularisation">): string | null {
  return approval.leave?.reason ?? approval.regularisation?.reason ?? null;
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
