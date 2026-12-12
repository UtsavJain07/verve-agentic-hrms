import type { Approval, BankChangeSubject, PayrollRunSubject } from "@/lib/api/types";
import { severitySummary } from "@/lib/payroll/anomalies";
import { periodLabel } from "@/lib/payroll/period";
import type { SeverityCounts } from "@/lib/payroll/views";

/*
 * The two approvals payroll adds, as the inbox shows them: a run waiting to
 * be finalized, and a bank account change waiting for HR. Neither carries
 * money (admins can list approvals); HR sees a run's totals from its summary.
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

/** Payroll runs are finalized one at a time, through the finalize dialog, so they never join a bulk decision. */
export function decidesInBulk(approval: Pick<Approval, "subject_type">): boolean {
  return approval.subject_type !== "payroll_run";
}
