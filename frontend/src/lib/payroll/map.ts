import type {
  BankChangeRequest,
  ComponentTotal,
  DepartmentPay,
  PayrollAnomaly,
  PayrollRun,
  Payslip,
  PayslipLine,
  PayslipListItem,
  RunSummary,
  TaxProjection,
  UserRef,
} from "@/lib/api/types";

import type { Preparers } from "./finalize";
import type { Money } from "./money";
import type {
  Actor,
  AnomalyView,
  BankChangeView,
  ComponentTotalView,
  DepartmentPayView,
  PayslipLineView,
  PayslipSummaryView,
  PayslipView,
  RunCardView,
  RunSummaryView,
  RunTotals,
  RunView,
  TaxView,
} from "./views";

/*
 * API answers turned into the view models the payroll screens draw (see
 * views.ts). This is the only place that knows how the API spells a field.
 */

export function actorOf(ref: UserRef | null | undefined): Actor | null {
  return ref ? { id: ref.id, name: ref.name } : null;
}

/** Who prepared a run (asked for its compute, or submitted it), from the run or an approval's subject. */
export function preparersOf(run: { computed_by: UserRef | null; submitted_by: UserRef | null }): Preparers {
  return { computedBy: actorOf(run.computed_by), submittedBy: actorOf(run.submitted_by) };
}

/** A run counts its people once a compute has started; a draft that never computed has none yet. */
function peopleOf(run: PayrollRun): number | null {
  return run.status === "draft" && run.computed_at === null ? null : run.people;
}

/** A run on the runs page. `net` comes from its summary, which the list does not carry. */
export function runCardOf(run: PayrollRun, net: Money | null = null): RunCardView {
  return {
    id: run.id,
    period: run.period,
    status: run.status,
    employees: peopleOf(run),
    net,
    computedBy: actorOf(run.computed_by),
    finalizedBy: actorOf(run.finalized_by),
    progress: run.status === "computing" ? { done: run.progress_done, total: run.progress_total } : null,
  };
}

export function runOf(run: PayrollRun): RunView {
  return {
    ...runCardOf(run),
    version: run.version,
    rulesVersion: run.rules_version,
    submittedBy: actorOf(run.submitted_by),
    paidBy: actorOf(run.paid_by),
    computedAt: run.computed_at,
    submittedAt: run.submitted_at,
    finalizedAt: run.finalized_at,
    paidAt: run.paid_at,
    lastError: run.last_error,
    actions: run.allowed_actions,
    openAnomalies: run.open_anomalies,
  };
}

export function totalsOf(summary: RunSummary): RunTotals {
  return {
    employees: summary.employees,
    gross: summary.gross,
    deductions: summary.deductions,
    net: summary.net,
    employer: summary.employer,
    ctc: summary.ctc,
    lopDays: summary.lop_days,
  };
}

function departmentPayOf(row: DepartmentPay, hues: ReadonlyMap<string, number>): DepartmentPayView {
  return {
    id: row.department_id,
    name: row.department_name,
    hue: hues.get(row.department_id) ?? null,
    employees: row.employees,
    gross: row.gross,
    deductions: row.deductions,
    net: row.net,
    employer: row.employer,
  };
}

function componentTotalOf(row: ComponentTotal): ComponentTotalView {
  return { kind: row.kind, code: row.code, label: row.label, amount: row.amount };
}

/** A run's summary; `hues` gives each department its colour, by id, when the departments are known. */
export function summaryOf(summary: RunSummary, hues: ReadonlyMap<string, number> = new Map()): RunSummaryView {
  return {
    ...totalsOf(summary),
    departments: summary.by_department.map((row) => departmentPayOf(row, hues)),
    components: summary.by_component.map(componentTotalOf),
  };
}

export function anomalyOf(anomaly: PayrollAnomaly): AnomalyView {
  return {
    id: anomaly.id,
    version: anomaly.version,
    rule: anomaly.rule,
    severity: anomaly.severity,
    status: anomaly.status,
    employee: { id: anomaly.employee.id, name: anomaly.employee.name, code: anomaly.employee.code },
    details: anomaly.details,
    note: anomaly.note,
    decidedBy: anomaly.accepted_by?.name ?? null,
    decidedAt: anomaly.accepted_at,
  };
}

function lineOf(line: PayslipLine): PayslipLineView {
  return { kind: line.kind, code: line.code, label: line.label, amount: line.amount };
}

function taxOf(tax: TaxProjection): TaxView {
  return {
    projectedIncome: tax.projected_income,
    standardDeduction: tax.standard_deduction,
    taxableIncome: tax.taxable_income,
    slabTax: tax.slab_tax,
    rebate: tax.rebate,
    marginalRelief: tax.marginal_relief,
    surcharge: tax.surcharge,
    cess: tax.cess,
    annualTax: tax.annual_tax,
    tdsToDate: tax.tds_to_date,
    monthsLeft: tax.months_left,
    tds: tax.tds,
  };
}

export function payslipOf(payslip: Payslip): PayslipView {
  return {
    id: payslip.id,
    period: payslip.period,
    person: {
      name: payslip.employee_name,
      code: payslip.employee_code,
      title: payslip.title,
      grade: payslip.grade,
      department: payslip.department_name,
      location: payslip.location_name,
      state: payslip.state,
      structure: payslip.structure_name || null,
      panMasked: payslip.pan_masked,
      bankMasked: payslip.bank_masked,
    },
    workingDays: payslip.working_days,
    eligibleDays: payslip.eligible_days,
    lopDays: payslip.lop_days,
    paidDays: payslip.paid_days,
    monthlyCtc: payslip.monthly_ctc,
    gross: payslip.gross,
    deductions: payslip.deductions,
    net: payslip.net,
    employer: payslip.employer,
    esiEligible: payslip.esi_eligible,
    lines: payslip.lines.map(lineOf),
    tax: taxOf(payslip.tax),
    rulesVersion: payslip.rules_version,
  };
}

export function payslipSummaryOf(item: PayslipListItem): PayslipSummaryView {
  return { id: item.id, period: item.period, gross: item.gross, deductions: item.deductions, net: item.net };
}

export function bankChangeOf(change: BankChangeRequest): BankChangeView {
  return { id: change.id, version: change.version, accountMasked: change.account_masked, reason: change.reason, status: change.status };
}
