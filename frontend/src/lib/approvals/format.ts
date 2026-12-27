import type { Approval, ApprovalStatus } from "@/lib/api/types";
import { formatDayShort } from "@/lib/time/calendar";
import { formatDays, formatSpan } from "@/lib/time/leave";

import {
  agentActionOf,
  askedThroughToken,
  bankChangeSubject,
  mcpActionOf,
  payrollRunSubject,
  requisitionSubject,
  rubricSubject,
  rubricSubjectOf,
  type WithAgentAction,
  type WithMcpAction,
  type WithRubric,
} from "./subjects";

/*
 * How an approval reads: who asks, what it is about, and how soon it is due.
 */

/** The parts of an approval that say what it is about: one subject is set, by its type. */
export type ApprovalSubjects = Pick<Approval, "kind" | "leave" | "regularisation" | "payroll_run" | "bank_change" | "requisition"> &
  WithAgentAction &
  WithRubric &
  WithMcpAction;

/** Who stands behind a request in the inbox: Vera proposes on the person's own behalf. */
export const PROPOSED_BY_VERA = "Proposed by Vera at your request";

/** The parts of an approval that say who stands behind it. */
type WithRequester = Pick<Approval, "kind" | "requested_by"> & WithAgentAction & WithMcpAction;

/**
 * "Priya Nair's request", "Vera's proposal" for an action Vera prepared, or
 * "the change asked through “VS Code”" for one an editor's agent asked for.
 */
export function requestName(approval: WithRequester): string {
  const change = mcpActionOf(approval);
  if (change) {
    return `the change asked through “${change.token_name}”`;
  }
  return agentActionOf(approval) ? "Vera's proposal" : `${approval.requested_by.name}'s request`;
}

/** "Priya Nair", "Vera" for a proposal of Vera's, or "Asked through “VS Code”" for a change asked for over MCP. */
export function requesterName(approval: WithRequester): string {
  const change = mcpActionOf(approval);
  if (change) {
    return askedThroughToken(change.token_name);
  }
  return agentActionOf(approval) ? "Vera" : approval.requested_by.name;
}

/**
 * "Casual leave, Fri 11 Dec to Mon 14 Dec (2 days)", "Attendance correction
 * for Wed 2 Dec", "Payroll for October 2026", "New bank account XXXXXXXX4321",
 * "Job opening: Backend Engineer (2 openings)", "Screening rubric: Senior
 * Backend Engineer (revision 2)", or the summary of what Vera or an editor's
 * agent proposes.
 */
export function subjectOf(approval: ApprovalSubjects): string {
  const proposal = agentActionOf(approval) ?? mcpActionOf(approval);
  if (proposal) {
    return proposal.summary;
  }
  if (approval.payroll_run) {
    return payrollRunSubject(approval.payroll_run);
  }
  if (approval.bank_change) {
    return bankChangeSubject({ accountMasked: approval.bank_change.account_masked });
  }
  if (approval.requisition) {
    return requisitionSubject(approval.requisition);
  }
  if (approval.rubric) {
    return rubricSubject(rubricSubjectOf(approval.rubric));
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

/** The requester's reason; a payroll run, a job opening and a rubric have none (their briefs say what they are). */
export function reasonOf(approval: ApprovalSubjects): string | null {
  return approval.leave?.reason ?? approval.regularisation?.reason ?? approval.bank_change?.reason ?? null;
}

const HOUR = 3_600_000;

/** "5 h" or "2 days": time left, rounded to what matters. */
function timeLeftText(left: number): string {
  if (left < 24 * HOUR) {
    return `${Math.max(1, Math.round(left / HOUR))} h`;
  }
  const days = Math.round(left / (24 * HOUR));
  return `${days} ${days === 1 ? "day" : "days"}`;
}

/** "Overdue", "Due in 5 h", "Due in 2 days": how soon a decision is due. */
export function dueText(dueAt: string, now: number): { text: string; overdue: boolean } {
  const left = Date.parse(dueAt) - now;
  return left <= 0 ? { text: "Overdue", overdue: true } : { text: `Due in ${timeLeftText(left)}`, overdue: false };
}

/** "Expires in 23 h" or "Expired": a proposal of Vera's lapses unless decided within a day. */
export function expiryText(expiresAt: string, now: number): { text: string; overdue: boolean } {
  const left = Date.parse(expiresAt) - now;
  return left <= 0 ? { text: "Expired", overdue: true } : { text: `Expires in ${timeLeftText(left)}`, overdue: false };
}

const MINUTE = 60_000;

/**
 * "Expires in 12 min" or "Expired": a change asked for over MCP lapses 15
 * minutes after it was asked for, so its time left is told in minutes.
 */
export function minutesLeftText(expiresAt: string, now: number): { text: string; overdue: boolean } {
  const left = Date.parse(expiresAt) - now;
  if (left <= 0) {
    return { text: "Expired", overdue: true };
  }
  return left < HOUR ? { text: `Expires in ${Math.max(1, Math.floor(left / MINUTE))} min`, overdue: false } : expiryText(expiresAt, now);
}

/** How soon the card's decision is due, or for a proposal of Vera's or an editor's agent, when it lapses. */
export function deadlineText(approval: Pick<Approval, "kind" | "due_at"> & WithAgentAction & WithMcpAction, now: number): { text: string; overdue: boolean } {
  const change = mcpActionOf(approval);
  if (change) {
    return minutesLeftText(change.expires_at, now);
  }
  const proposal = agentActionOf(approval);
  return proposal ? expiryText(proposal.expires_at, now) : dueText(approval.due_at, now);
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
