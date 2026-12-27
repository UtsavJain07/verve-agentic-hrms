import type { AuditEvent, AuditVerifyResult } from "@/lib/api/types";

/*
 * The audit log in words: event times, what an event changed, and the
 * verdict of a hash-chain check. Kept free of React so every rule can be
 * unit tested on its own.
 */

export type Channel = AuditEvent["channel"];

/** Where a change came from, as people say it. */
export const CHANNEL_LABELS: Record<Channel, string> = {
  ui: "Web app",
  agent: "AI agent",
  mcp: "MCP client",
  system: "System",
};

/**
 * What the API calls each kind of thing it writes events about, in the
 * filter's order (alphabetical by name).
 */
const ENTITY_LABELS = {
  announcement: "Announcement",
  application: "Application",
  approval: "Approval",
  attendance: "Attendance",
  regularisation: "Attendance correction",
  job: "Background job",
  bank_change: "Bank-account change",
  candidate: "Candidate",
  checklist: "Checklist",
  checklist_task: "Checklist task",
  checklist_template: "Checklist template",
  analytics_query: "Data question",
  seed: "Demo data",
  department: "Department",
  employee: "Employee",
  fairness_audit: "Fairness audit",
  goal: "Goal",
  interview: "Interview",
  requisition: "Job opening",
  key_result: "Key result",
  knowledge: "Knowledge",
  leave_request: "Leave request",
  leave_type: "Leave type",
  ninebox_placement: "9-box placement",
  offer: "Offer",
  location: "Office",
  compensation: "Pay",
  payroll_anomaly: "Payroll anomaly",
  payroll_run: "Payroll run",
  analytics_pin: "Pinned chart",
  document: "Policy",
  document_version: "Policy version",
  employee_private: "Private record",
  resume: "Resume",
  review: "Review",
  review_cycle: "Review cycle",
  salary_structure: "Salary structure",
  scorecard: "Scorecard",
  screening_batch: "Screening batch",
  rubric: "Screening rubric",
  user: "User",
  agent_action: "Vera action",
  agent_run: "Vera run",
  access_token: "Access token",
  mcp_action: "AI connection change",
} as const satisfies Record<string, string>;

/** The kinds of things the API writes events about, for the filter. */
export const ENTITY_TYPES = Object.keys(ENTITY_LABELS) as (keyof typeof ENTITY_LABELS)[];

/** Things whose id is a person's employee id, so the log can link to their profile. */
const ABOUT_A_PERSON = new Set(["employee", "employee_private", "compensation"]);

export interface AuditActionGroup {
  label: string;
  actions: readonly string[];
}

/**
 * Every action the API records, grouped for the filter (the API matches an
 * action exactly). A backend test checks this list against the actions the
 * API's code records, so a new action cannot be left out.
 */
export const AUDIT_ACTION_GROUPS: readonly AuditActionGroup[] = [
  {
    label: "AI connections",
    actions: [
      "access_token.created",
      "access_token.expired",
      "access_token.revoked",
      "mcp_action.approved",
      "mcp_action.executed",
      "mcp_action.expired",
      "mcp_action.failed",
      "mcp_action.proposed",
      "mcp_action.rejected",
    ],
  },
  {
    label: "Analytics",
    actions: ["analytics.query_rejected", "analytics.scope_tampered", "analytics_pin.created", "analytics_pin.deleted"],
  },
  {
    label: "Announcements",
    actions: [
      "announcement.archived",
      "announcement.created",
      "announcement.deleted",
      "announcement.published",
      "announcement.scheduled",
      "announcement.updated",
    ],
  },
  { label: "Approvals", actions: ["approval.decided"] },
  {
    label: "Attendance",
    actions: [
      "attendance.auto_closed",
      "attendance.clocked_in",
      "attendance.clocked_out",
      "attendance.corrected",
      "regularisation.approved",
      "regularisation.cancelled",
      "regularisation.rejected",
      "regularisation.requested",
    ],
  },
  { label: "Background jobs", actions: ["job.retried"] },
  {
    label: "Bank accounts",
    actions: [
      "bank_change.approved",
      "bank_change.cancelled",
      "bank_change.rejected",
      "bank_change.requested",
      "employee.bank_changed",
    ],
  },
  { label: "Demo data", actions: ["seed.generated"] },
  { label: "Departments and offices", actions: ["department.created", "department.updated", "location.created"] },
  { label: "Goals", actions: ["goal.created", "goal.updated", "key_result.created", "key_result.updated"] },
  {
    label: "Knowledge",
    actions: [
      "document.archived",
      "document.created",
      "document.updated",
      "document_version.discarded",
      "document_version.failed",
      "document_version.indexed",
      "document_version.published",
      "document_version.superseded",
      "document_version.uploaded",
      "knowledge.reindex_requested",
    ],
  },
  {
    label: "Leave",
    actions: [
      "leave_balance.adjusted",
      "leave_request.approved",
      "leave_request.cancelled",
      "leave_request.created",
      "leave_request.rejected",
      "leave_request.withdrawn",
      "leave_type.created",
      "leave_type.updated",
    ],
  },
  {
    label: "Onboarding",
    actions: [
      "checklist.cancelled",
      "checklist.created",
      "checklist_task.completed",
      "checklist_task.reopened",
      "checklist_task.skipped",
      "checklist_template.created",
      "checklist_template.updated",
    ],
  },
  {
    label: "Pay",
    actions: [
      "compensation.break_glass_read",
      "compensation.created",
      "salary_structure.created",
      "salary_structure.updated",
    ],
  },
  {
    label: "Payroll",
    actions: [
      "payroll.compute_failed",
      "payroll.compute_requested",
      "payroll.computed",
      "payroll.created",
      "payroll.finalized",
      "payroll.paid",
      "payroll.reopened",
      "payroll.returned",
      "payroll.submitted",
      "payroll_anomaly.accepted",
      "payslip.break_glass_read",
    ],
  },
  {
    label: "People",
    actions: [
      "employee.created",
      "employee.demoted",
      "employee.exit_completed",
      "employee.exited",
      "employee.promoted",
      "employee.transferred",
      "employee.updated",
      "employee_private.updated",
    ],
  },
  {
    label: "Recruiting",
    actions: [
      "application.created",
      "application.hired",
      "application.moved",
      "candidate.created",
      "candidate.updated",
      "fairness_audit.finished",
      "fairness_audit.requested",
      "interview.cancelled",
      "interview.scheduled",
      "interview.updated",
      "offer.accepted",
      "offer.created",
      "offer.declined",
      "offer.sent",
      "offer.updated",
      "offer.withdrawn",
      "requisition.approved",
      "requisition.blind_screening_changed",
      "requisition.closed",
      "requisition.created",
      "requisition.deleted",
      "requisition.held",
      "requisition.rejected",
      "requisition.reopened",
      "requisition.submitted",
      "requisition.updated",
      "requisition.withdrawn",
      "resume.replaced",
      "resume.uploaded",
      "rubric.approved",
      "rubric.created",
      "rubric.drafted",
      "rubric.rejected",
      "rubric.submitted",
      "rubric.superseded",
      "rubric.updated",
      "scorecard.submitted",
      "screening.finished",
      "screening.requested",
    ],
  },
  {
    label: "Reviews",
    actions: [
      "ninebox.placed",
      "review.completed",
      "review.self_submitted",
      "review_cycle.activated",
      "review_cycle.closed",
      "review_cycle.created",
      "review_cycle.updated",
    ],
  },
  {
    label: "Users and sign-in",
    actions: [
      "auth.login",
      "auth.login_failed",
      "auth.logout",
      "auth.refresh_reused",
      "notification_preferences.updated",
      "user.created",
      "user.password_changed",
      "user.password_set",
      "user.sessions_revoked",
      "user.updated",
    ],
  },
  {
    label: "Vera",
    actions: [
      "agent_action.approved",
      "agent_action.edited",
      "agent_action.executed",
      "agent_action.expired",
      "agent_action.failed",
      "agent_action.rejected",
      "agent_run.cancelled",
      "agent_run.interrupted",
      "agent_run.replayed",
      "agent_run.resumed",
    ],
  },
];

const EVENT_TIME = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" });

/** "10 Dec 2026, 4:22 am", in the browser's own time zone. */
export function formatEventTime(timestamp: string): string {
  const instant = Date.parse(timestamp);
  return Number.isNaN(instant) ? timestamp : EVENT_TIME.format(instant);
}

/** "first_name" → "First name", "manager_id" → "Manager ID". */
export function humanizeKey(key: string): string {
  const words = key.split("_").filter(Boolean);
  const text = words.map((word) => (word === "id" ? "ID" : word)).join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "employee_private" → "Private record"; kinds the web app does not know yet are humanized. */
export function entityLabel(type: string): string {
  const labels: Partial<Record<string, string>> = ENTITY_LABELS;
  return labels[type] ?? humanizeKey(type);
}

/** The profile an event is about, or null when it is not about a person. */
export function profileHref(event: Pick<AuditEvent, "entity_type" | "entity_id">): string | null {
  return event.entity_id && ABOUT_A_PERSON.has(event.entity_type) ? `/app/people/${event.entity_id}` : null;
}

/** A logged value as text: "empty" for nothing, Yes/No for flags, lists joined, anything else as compact JSON. */
export function formatAuditValue(value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return "empty";
  }
  if (typeof value === "boolean") {
    return value ? "Yes" : "No";
  }
  if (typeof value === "string" || typeof value === "number") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value.length === 0 ? "empty" : value.map((item) => formatAuditValue(item)).join(", ");
  }
  return JSON.stringify(value);
}

export interface FieldChange {
  field: string;
  label: string;
  /** The value before, or null when the event does not mention one (a creation has no before). */
  before: string | null;
  /** The value after, or null when the event does not mention one. */
  after: string | null;
}

/**
 * What an event changed, field by field: every key of `before` and `after`
 * once, in alphabetical order so the same event always reads the same way.
 */
export function fieldChanges(
  before: Record<string, unknown> | null,
  after: Record<string, unknown> | null,
): FieldChange[] {
  const fields = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])].sort();
  return fields.map((field) => ({
    field,
    label: humanizeKey(field),
    before: before && field in before ? formatAuditValue(before[field]) : null,
    after: after && field in after ? formatAuditValue(after[field]) : null,
  }));
}

/** Why a chain check fails, for each reason the API gives. */
const VERIFY_REASONS: Record<string, string> = {
  "hash mismatch": "Its contents were changed after it was written, so they no longer match its hash.",
  "broken link": "The event before it was changed or replaced, so the link between the two no longer holds.",
  "missing event": "An event before it was deleted, leaving a gap in the chain.",
  "unchained event": "It was never added to the chain, so nothing vouches for it.",
};

/** One plain sentence for a failure reason. */
export function verifyReasonText(reason: string | null): string {
  return (reason && VERIFY_REASONS[reason]) ?? "It does not match the chain.";
}

export interface ChainVerdict {
  ok: boolean;
  headline: string;
  detail: string;
}

/** The result of a chain check in words: the headline for the badge and a sentence or two below it. */
export function chainVerdict(result: AuditVerifyResult): ChainVerdict {
  const checkedAt = formatEventTime(result.verified_at);
  const events = `${result.checked} ${result.checked === 1 ? "event" : "events"}`;
  if (result.ok) {
    let finding = `All ${events} are unchanged and linked in order.`;
    if (result.checked === 0) {
      finding = "There are no events to check yet.";
    } else if (result.checked === 1) {
      finding = "The only event is unchanged.";
    }
    return { ok: true, headline: "Chain intact", detail: `${finding} Checked ${checkedAt}.` };
  }
  const which = result.first_broken_seq === null ? "An event" : `Event #${result.first_broken_seq}`;
  return {
    ok: false,
    headline: "Chain broken",
    detail: `${which} fails the check. ${verifyReasonText(result.reason)} ${events} checked ${checkedAt}.`,
  };
}

/**
 * Which of `tileCount` tiles stands for the first broken event, roughly where
 * it sits in the chain; null when the chain is intact.
 */
export function brokenTileIndex(result: AuditVerifyResult, tileCount: number): number | null {
  if (result.ok) {
    return null;
  }
  if (result.first_broken_seq === null || result.checked <= 0) {
    return tileCount - 1;
  }
  const share = (result.first_broken_seq - 1) / result.checked;
  return Math.min(tileCount - 1, Math.max(0, Math.floor(share * tileCount)));
}
