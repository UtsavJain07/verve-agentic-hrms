import type {
  AgentActionSubject,
  Approval,
  BankChangeSubject,
  CopilotRisk,
  EmploymentType,
  McpActionSubject,
  PayrollRunSubject,
  RequisitionSubject,
} from "@/lib/api/types";
import { severitySummary } from "@/lib/payroll/anomalies";
import { periodLabel } from "@/lib/payroll/period";
import type { SeverityCounts } from "@/lib/payroll/views";

/*
 * The approvals payroll, hiring and Vera add, as the inbox shows them: a run
 * waiting to be finalized, a bank account change, a job opening and a
 * screening rubric waiting for HR, and an action Vera or an editor's agent
 * proposed, waiting for the person who asked for it. None carries money (admins can list approvals); HR sees a run's totals
 * from its summary, and a job's pay is decided in its offers.
 */

/** A payroll run waiting for its second pair of eyes (the API's PayrollRunSubject). */
export interface PayrollRunSubjectView {
  runId: string;
  period: string;
  /** People in the run. */
  employees: number;
  /** Names of who computed and who submitted it. */
  computedBy: string | null;
  submittedBy: string | null;
  /** Anomalies still open (medium and low only: high ones block review). */
  openAnomalies: SeverityCounts;
}

/** A request to send someone's pay to a new account (the API's BankChangeSubject). */
export interface BankChangeSubjectView {
  /** All but the last four digits masked: "XXXXXXXX1234". */
  accountMasked: string;
  reason: string | null;
}

/** "Payroll for October 2026". */
export function payrollRunSubject(subject: Pick<PayrollRunSubjectView, "period">): string {
  return `Payroll for ${periodLabel(subject.period)}`;
}

/** "New bank account XXXXXXXX1234". */
export function bankChangeSubject(subject: Pick<BankChangeSubjectView, "accountMasked">): string {
  return `New bank account ${subject.accountMasked}`;
}

/** "Meera Iyer computed and submitted it" or "Meera Iyer computed it; Rohan Kulkarni submitted it". */
export function preparedBy(subject: Pick<PayrollRunSubjectView, "computedBy" | "submittedBy">): string {
  const { computedBy, submittedBy } = subject;
  if (computedBy && submittedBy) {
    return computedBy === submittedBy ? `${computedBy} computed and submitted it` : `${computedBy} computed it; ${submittedBy} submitted it`;
  }
  if (computedBy || submittedBy) {
    return computedBy ? `${computedBy} computed it` : `${submittedBy} submitted it`;
  }
  return "Prepared by HR";
}

/** "2 open: 1 medium and 1 low" or "None open". */
export function openAnomaliesText(counts: SeverityCounts): string {
  const open = counts.high + counts.medium + counts.low;
  return open === 0 ? "None open" : `${open} open: ${severitySummary(counts)}`;
}

/** A payroll approval's subject as the brief shows it; the approval's subject id is the run's. */
export function payrollRunSubjectOf(approval: Pick<Approval, "subject_id"> & { payroll_run: PayrollRunSubject }): PayrollRunSubjectView {
  const subject = approval.payroll_run;
  return {
    runId: approval.subject_id,
    period: subject.period,
    employees: subject.people,
    computedBy: subject.computed_by?.name ?? null,
    submittedBy: subject.submitted_by?.name ?? null,
    openAnomalies: subject.open_anomalies,
  };
}

export function bankChangeSubjectOf(subject: BankChangeSubject): BankChangeSubjectView {
  return { accountMasked: subject.account_masked, reason: subject.reason };
}

/**
 * Payroll runs are finalized one at a time, through the finalize dialog, and
 * screening rubrics are read whole before they decide how every applicant is
 * scored, so neither joins a bulk decision.
 */
export function decidesInBulk(approval: Pick<Approval, "subject_type">): boolean {
  return approval.subject_type !== "payroll_run" && approval.subject_type !== "rubric";
}

/** A job opening waiting for HR to open it (the API's RequisitionSubject). */
export interface RequisitionSubjectView {
  title: string;
  department: string;
  office: string;
  employmentType: EmploymentType;
  openings: number;
  gradeFrom: string | null;
  gradeTo: string | null;
  hiringManager: string;
}

/** "Job opening: Backend Engineer (2 openings)". */
export function requisitionSubject(subject: Pick<RequisitionSubjectView, "title" | "openings">): string {
  return `Job opening: ${subject.title} (${subject.openings} ${subject.openings === 1 ? "opening" : "openings"})`;
}

/** "L2 to L3", "L3", "L2 or above", "Up to L3", or null when the job names no grade. */
export function gradeRangeText(from: string | null, to: string | null): string | null {
  if (from && to) {
    return from === to ? from : `${from} to ${to}`;
  }
  if (from) {
    return `${from} or above`;
  }
  return to ? `Up to ${to}` : null;
}

export function requisitionSubjectOf(subject: RequisitionSubject): RequisitionSubjectView {
  return {
    title: subject.title,
    department: subject.department.name,
    office: subject.location.name,
    employmentType: subject.employment_type,
    openings: subject.openings,
    gradeFrom: subject.grade_from,
    gradeTo: subject.grade_to,
    hiringManager: subject.hiring_manager_name,
  };
}

/* Screening rubrics */

/** A job's screening rubric waiting for another HR person. */
export type RubricSubject = NonNullable<Approval["rubric"]>;

/** The part of an approval that holds a rubric, set for rubric approvals only. */
export type WithRubric = Pick<Approval, "rubric">;

/** A rubric as the inbox card shows it. */
export interface RubricSubjectView {
  jobTitle: string;
  revision: number;
  draftedByAi: boolean;
  criteria: { name: string; weight: number; mustHave: boolean }[];
}

/** The rubric behind an approval, when it is one. */
export function rubricOf(approval: Pick<Approval, "subject_type"> & WithRubric): RubricSubject | null {
  return approval.rubric ?? null;
}

/** "Screening rubric: Senior Backend Engineer (revision 2)". */
export function rubricSubject(subject: Pick<RubricSubjectView, "jobTitle" | "revision">): string {
  return `Screening rubric: ${subject.jobTitle} (revision ${subject.revision})`;
}

export function rubricSubjectOf(subject: RubricSubject): RubricSubjectView {
  return {
    jobTitle: subject.job_title,
    revision: subject.revision,
    draftedByAi: subject.drafted_by_ai,
    criteria: subject.criteria.map((criterion) => ({ name: criterion.name, weight: criterion.weight, mustHave: criterion.must_have })),
  };
}

/* Vera's proposals */

export type { AgentActionSubject };
export type Risk = CopilotRisk;

/** The parts of an approval that say whether it is a proposal of Vera's. */
export type WithAgentAction = Pick<Approval, "kind" | "agent_action">;

/** Vera's proposal behind an approval, when it is one (the API fills it for the `agent_action` kind only). */
export function agentActionOf(approval: WithAgentAction): AgentActionSubject | null {
  return approval.kind === "agent_action" ? (approval.agent_action ?? null) : null;
}

/** One value the action changes: what it is now (if anything) and what it would be. */
export interface PreviewRowView {
  label: string;
  before: string | null;
  after: string;
}

/** Vera's proposal as the inbox card shows it: its preview is its brief. */
export interface AgentActionView {
  summary: string;
  title: string;
  rows: PreviewRowView[];
  flags: string[];
  notes: string[];
  risk: CopilotRisk;
  conversationHref: string;
  expiresAt: string;
}

/** The conversation a proposal came from, on the Vera page. */
export function conversationHref(threadId: string): string {
  return `/app/vera?thread=${encodeURIComponent(threadId)}`;
}

/** The rows a preview shows, each with what it is now (if anything) and what it would be. */
function previewRowsOf(preview: AgentActionSubject["preview"]): PreviewRowView[] {
  return (preview.rows ?? []).map((row) => ({ label: row.label, before: row.before ?? null, after: row.after }));
}

export function agentActionSubjectOf(subject: AgentActionSubject): AgentActionView {
  const { preview } = subject;
  return {
    summary: subject.summary,
    title: preview.title,
    rows: previewRowsOf(preview),
    flags: preview.flags ?? [],
    notes: preview.notes ?? [],
    risk: subject.risk,
    conversationHref: conversationHref(subject.thread_id),
    expiresAt: subject.expires_at,
  };
}

/** How much could go wrong, in words: colour never says it alone. */
export const RISK_LABELS: Record<CopilotRisk, string> = {
  low: "Low risk",
  medium: "Medium risk",
  high: "High risk",
};

/** Low is jade, medium amber, high vermilion. */
export const RISK_TONES: Record<CopilotRisk, "success" | "warning" | "danger"> = {
  low: "success",
  medium: "warning",
  high: "danger",
};

/* Changes an editor's agent asked for over MCP */

export type { McpActionSubject };

/** The parts of an approval that say whether it is a change asked for over MCP. */
export type WithMcpAction = Pick<Approval, "subject_type" | "mcp_action">;

/**
 * The change an MCP client asked for behind an approval, when it is one. Its
 * client could not show a confirmation form, so it waits in the asker's own
 * inbox (the API fills it for the `mcp_action` subject only).
 */
export function mcpActionOf(approval: WithMcpAction): McpActionSubject | null {
  return approval.subject_type === "mcp_action" ? (approval.mcp_action ?? null) : null;
}

/** A change asked for over MCP as the inbox card shows it: its preview is its brief. */
export interface McpActionView {
  summary: string;
  title: string;
  rows: PreviewRowView[];
  flags: string[];
  notes: string[];
  risk: CopilotRisk;
  /** The tool that makes the change, such as `decide_approval`. */
  tool: string;
  /** The access token the client used, by its name. */
  tokenName: string;
  /** The name the client gave itself, when it gave one. */
  clientName: string | null;
  expiresAt: string;
}

export function mcpActionSubjectOf(subject: McpActionSubject): McpActionView {
  const { preview } = subject;
  return {
    summary: subject.summary,
    title: preview.title,
    rows: previewRowsOf(preview),
    flags: preview.flags ?? [],
    notes: preview.notes ?? [],
    risk: subject.risk,
    tool: subject.tool,
    tokenName: subject.token_name,
    clientName: subject.client_name,
    expiresAt: subject.expires_at,
  };
}

/** "Asked through “VS Code”": who stands behind the change, by the token's name. */
export function askedThroughToken(tokenName: string): string {
  return `Asked through “${tokenName}”`;
}

/** "Asked from Visual Studio Code through the token “VS Code”", or through the token alone when the client gave no name. */
export function askedFrom(view: Pick<McpActionView, "clientName" | "tokenName">): string {
  return view.clientName ? `Asked from ${view.clientName} through the token “${view.tokenName}”` : `Asked through the token “${view.tokenName}”`;
}
