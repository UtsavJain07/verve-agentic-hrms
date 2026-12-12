import type { Money } from "./money";

/*
 * What the payroll and payslip screens show, as small plain shapes. Each
 * mirrors one API answer (named beside it) but keeps only what is drawn, in
 * the names the components use. The pages turn API answers into these, so a
 * component never depends on how the API happens to spell a field.
 */

/** A run's place in its life: draft → computing → computed → in review → finalized → paid. */
export type RunStatus = "draft" | "computing" | "computed" | "in_review" | "finalized" | "paid";

/** What the signed-in person may do to a run now, as the API's `allowed_actions` says. */
export type RunAction = "compute" | "submit_review" | "finalize" | "reopen" | "mark_paid";

export type Severity = "high" | "medium" | "low";
export type AnomalyStatus = "open" | "accepted" | "fixed";
export type AnomalyRule =
  | "net_change"
  | "net_not_positive"
  | "lop_over"
  | "tds_jump"
  | "esi_flip"
  | "missing_bank"
  | "proration_mismatch"
  | "compute_error";

/** A payslip line's side: pay earned, taken from it, or paid by the company on top. */
export type LineKind = "earning" | "deduction" | "employer";

/** How far a compute has got: people done out of people to do. */
export interface Progress {
  done: number;
  total: number;
}

export type SeverityCounts = Readonly<Record<Severity, number>>;

/** Someone who acted on a run (the API's UserRef): the user's id, to tell whether it was the viewer, and their name. */
export interface Actor {
  id: string;
  name: string;
}

/** One run on the runs page (the API's PayrollRun, as listed). */
export interface RunCardView {
  id: string;
  /** "2026-10". */
  period: string;
  status: RunStatus;
  /** People in the run, once it has been computed. */
  employees: number | null;
  /** Net pay of the whole run, when the list carries it. */
  net: Money | null;
  /** Who asked for the latest compute. */
  computedBy: Actor | null;
  finalizedBy: Actor | null;
  /** Only while computing. */
  progress: Progress | null;
}

/** One run in full (the API's PayrollRun, with its ETag version). */
export interface RunView extends RunCardView {
  version: number;
  rulesVersion: string | null;
  submittedBy: Actor | null;
  paidBy: Actor | null;
  computedAt: string | null;
  submittedAt: string | null;
  finalizedAt: string | null;
  paidAt: string | null;
  /** Why the last compute stopped, when it did. */
  lastError: string | null;
  actions: readonly RunAction[];
  openAnomalies: SeverityCounts;
}

/** A run's totals (the API's RunSummary without its breakdowns). */
export interface RunTotals {
  employees: number;
  gross: Money;
  deductions: Money;
  net: Money;
  /** Every employer contribution, inside the cost to company or paid on top of it. */
  employer: Money;
  /** The month's cost to company: gross pay plus the employer contributions inside it. */
  ctc: Money;
  /** Days of loss of pay across the run, a decimal string. */
  lopDays: string;
}

/** One department's share of a run (the API's DepartmentPay). */
export interface DepartmentPayView {
  id: string;
  name: string;
  /** The department's colour (0 to 7), when known. */
  hue: number | null;
  employees: number;
  gross: Money;
  deductions: Money;
  net: Money;
  employer: Money;
}

/** One payslip line summed over a run (the API's ComponentTotal). */
export interface ComponentTotalView {
  kind: LineKind;
  code: string;
  label: string;
  amount: Money;
}

/** A run's summary (the API's RunSummary). */
export interface RunSummaryView extends RunTotals {
  departments: readonly DepartmentPayView[];
  components: readonly ComponentTotalView[];
}

/** One anomaly on a run (the API's PayrollAnomaly). */
export interface AnomalyView {
  id: string;
  version: number;
  rule: AnomalyRule;
  severity: Severity;
  status: AnomalyStatus;
  employee: { id: string; name: string; code: string };
  /** The numbers behind the flag, as decimal strings by name. */
  details: Readonly<Record<string, string>>;
  /** Why it was accepted, once it was. */
  note: string | null;
  /** Who accepted it: the name in the API's `accepted_by`. */
  decidedBy: string | null;
  decidedAt: string | null;
}

/** One line of a payslip (the API's PayslipLine). */
export interface PayslipLineView {
  kind: LineKind;
  code: string;
  label: string;
  amount: Money;
}

/** How this month's income tax was worked out (the API's TaxProjection). */
export interface TaxView {
  projectedIncome: Money;
  standardDeduction: Money;
  taxableIncome: Money;
  slabTax: Money;
  rebate: Money;
  marginalRelief: Money;
  surcharge: Money;
  cess: Money;
  annualTax: Money;
  /** Income tax already deducted this financial year, before this month. */
  tdsToDate: Money;
  /** Months left in the financial year, this one included. */
  monthsLeft: number;
  /** This month's deduction. */
  tds: Money;
}

/** The person as they were in the payslip's month (the payslip's own snapshot). */
export interface PayslipPerson {
  name: string;
  code: string;
  title: string;
  grade: string;
  department: string;
  location: string;
  /** The state's two-letter code, which sets professional tax. */
  state: string;
  structure: string | null;
  panMasked: string | null;
  bankMasked: string | null;
}

/** One payslip in full (the API's Payslip). Days are decimal strings, such as "21.0" or "1.5". */
export interface PayslipView {
  id: string;
  period: string;
  person: PayslipPerson;
  workingDays: string;
  eligibleDays: string;
  lopDays: string;
  paidDays: string;
  monthlyCtc: Money;
  gross: Money;
  deductions: Money;
  net: Money;
  employer: Money;
  esiEligible: boolean;
  lines: readonly PayslipLineView[];
  tax: TaxView | null;
  rulesVersion: string;
}

/** One payslip in a list (the API's PayslipListItem). */
export interface PayslipSummaryView {
  id: string;
  period: string;
  gross: Money;
  deductions: Money;
  net: Money;
}

export type BankChangeStatus = "pending" | "approved" | "rejected" | "cancelled";

/** A request to change one's bank account (the API's BankChangeRequest). The full number is never kept. */
export interface BankChangeView {
  id: string;
  version: number;
  accountMasked: string;
  reason: string | null;
  status: BankChangeStatus;
}
