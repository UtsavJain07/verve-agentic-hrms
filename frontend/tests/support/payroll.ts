import type { BankChangeRequest, PayrollAnomaly, PayrollRun, Payslip, PayslipListItem, RunSummary, UserRef } from "@/lib/api/types";
import { addMoney } from "@/lib/payroll/money";
import type {
  Actor,
  AnomalyView,
  ComponentTotalView,
  DepartmentPayView,
  PayslipLineView,
  PayslipSummaryView,
  PayslipView,
  RunSummaryView,
  RunTotals,
  RunView,
  TaxView,
} from "@/lib/payroll/views";
import type { Viewer } from "@/lib/session/viewer";

import { person } from "./approvals";

/*
 * Payroll as the screens see it, for tests: one run of 240 synthetic people
 * in October 2026, its summary, anomalies and one payslip. Each mirrors an
 * API schema (named beside it) field for field, in the view's names; the
 * amounts add up the way the server's do (net = gross − deductions; the
 * run's parts sum to its totals).
 */

/** Someone who acted on a run, with a user id made from their name. */
export function actor(name: string): Actor {
  return { id: `user-${name.toLowerCase().replace(/\s+/g, "-")}`, name };
}

export const MEERA = actor("Meera Iyer");
export const ROHAN = actor("Rohan Kulkarni");

/** RunSummary's totals. The cost to company is gross pay plus the employer's provident fund, which every structure here pays inside it. */
export const RUN_TOTALS: RunTotals = {
  employees: 240,
  ctc: "29750000.00",
  gross: "27650000.00",
  employer: "2100000.00",
  deductions: "4900000.00",
  net: "22750000.00",
  lopDays: "38.5",
};

/** RunSummary.by_component. */
export const RUN_COMPONENTS: ComponentTotalView[] = [
  { kind: "earning", code: "BASIC", label: "Basic", amount: "13825000.00" },
  { kind: "earning", code: "HRA", label: "House rent allowance", amount: "5530000.00" },
  { kind: "earning", code: "SPECIAL", label: "Special allowance", amount: "8295000.00" },
  { kind: "deduction", code: "PT", label: "Professional tax", amount: "60000.00" },
  { kind: "deduction", code: "PF_EE", label: "Provident fund", amount: "1820000.00" },
  { kind: "deduction", code: "TDS", label: "Income tax (TDS)", amount: "3020000.00" },
  { kind: "employer", code: "PF_ER", label: "Employer provident fund", amount: "2100000.00" },
];

/** RunSummary.by_department. */
export const RUN_DEPARTMENTS: DepartmentPayView[] = [
  { id: "dept-people", name: "People", hue: 5, employees: 50, gross: "4950000.00", deductions: "800000.00", net: "4150000.00", employer: "390000.00" },
  { id: "dept-eng", name: "Engineering", hue: 4, employees: 120, gross: "15800000.00", deductions: "3050000.00", net: "12750000.00", employer: "1150000.00" },
  { id: "dept-sales", name: "Sales", hue: 2, employees: 70, gross: "6900000.00", deductions: "1050000.00", net: "5850000.00", employer: "560000.00" },
];

export const RUN_SUMMARY: RunSummaryView = { ...RUN_TOTALS, departments: RUN_DEPARTMENTS, components: RUN_COMPONENTS };

/** PayrollRun, in review: Meera computed and submitted it. */
export function run(overrides: Partial<RunView> = {}): RunView {
  return {
    id: "run-2026-10",
    period: "2026-10",
    status: "in_review",
    employees: 240,
    net: "22750000.00",
    computedBy: MEERA,
    finalizedBy: null,
    progress: null,
    version: 7,
    rulesVersion: "FY2026-27+3f9a1c2b7d4e",
    submittedBy: MEERA,
    paidBy: null,
    computedAt: "2026-10-28T06:10:00Z",
    submittedAt: "2026-10-28T07:30:00Z",
    finalizedAt: null,
    paidAt: null,
    lastError: null,
    actions: ["reopen"],
    openAnomalies: { high: 0, medium: 1, low: 1 },
    ...overrides,
  };
}

/** PayrollAnomaly, open unless overridden. */
export function anomaly(id: string, overrides: Partial<AnomalyView> = {}): AnomalyView {
  return {
    id,
    version: 1,
    rule: "net_change",
    severity: "medium",
    status: "open",
    employee: { id: `emp-${id}`, name: "Anika Rao", code: "VRV-0412" },
    details: { change: "0.2656", net: "81000.00", previous_net: "64000.00", previous_period: "2026-09", threshold: "0.20" },
    note: null,
    decidedBy: null,
    decidedAt: null,
    ...overrides,
  };
}

/** The anomalies of a computed run: one of each severity open, one accepted, one fixed. */
export const ANOMALIES: AnomalyView[] = [
  anomaly("a-lop", {
    rule: "lop_over",
    severity: "low",
    employee: { id: "emp-farhan", name: "Farhan Ali", code: "VRV-0233" },
    details: { limit: "5", lop_days: "6.5" },
  }),
  anomaly("a-bank", {
    rule: "missing_bank",
    severity: "high",
    employee: { id: "emp-dev", name: "Dev Malhotra", code: "VRV-0187" },
    details: { has_bank: "false" },
  }),
  anomaly("a-net"),
  anomaly("a-tds", {
    rule: "tds_jump",
    status: "accepted",
    employee: { id: "emp-isha", name: "Isha Menon", code: "VRV-0098" },
    details: { change: "0.6905", previous_period: "2026-09", previous_tds: "4200.00", tds: "7100.00", threshold: "0.50" },
    note: "Bonus paid this month; tax catches up as expected.",
    decidedBy: "Meera Iyer",
    decidedAt: "2026-10-28T07:10:00Z",
  }),
  anomaly("a-esi", {
    rule: "esi_flip",
    status: "fixed",
    employee: { id: "emp-omar", name: "Omar Siddiqui", code: "VRV-0305" },
    details: { esi_eligible: "false", previous_esi_eligible: "true", previous_period: "2026-09" },
  }),
];

/** TaxProjection for someone with ₹14 lakh of projected income, six months into the year. */
export const TAX: TaxView = {
  projectedIncome: "1400000.00",
  standardDeduction: "75000.00",
  taxableIncome: "1325000.00",
  slabTax: "88750.00",
  rebate: "0.00",
  marginalRelief: "0.00",
  surcharge: "0.00",
  cess: "3550.00",
  annualTax: "92300.00",
  tdsToDate: "46150.00",
  monthsLeft: 6,
  tds: "7692.00",
};

/** PayslipLine rows of one payslip, in the payslip's order. */
export const PAYSLIP_LINES: PayslipLineView[] = [
  { kind: "earning", code: "BASIC", label: "Basic", amount: "55909.00" },
  { kind: "earning", code: "HRA", label: "House rent allowance", amount: "22364.00" },
  { kind: "earning", code: "SPECIAL", label: "Special allowance", amount: "31868.00" },
  { kind: "deduction", code: "PF_EE", label: "Provident fund", amount: "1800.00" },
  { kind: "deduction", code: "PT", label: "Professional tax", amount: "200.00" },
  { kind: "deduction", code: "TDS", label: "Income tax (TDS)", amount: "7692.00" },
  { kind: "employer", code: "PF_ER", label: "Employer provident fund", amount: "1800.00" },
];

/** Payslip: Priya's October, paid for 20.5 of 22 days (₹1,20,000 a month, prorated). */
export function payslip(overrides: Partial<PayslipView> = {}): PayslipView {
  return {
    id: "slip-2026-10",
    period: "2026-10",
    person: {
      name: "Priya Nair",
      code: "VRV-0001",
      title: "Software Engineer",
      grade: "L3",
      department: "Engineering",
      location: "Bengaluru",
      state: "KA",
      structure: "Standard",
      panMasked: "XXXXXX234F",
      bankMasked: "XXXXXXXX4321",
    },
    workingDays: "22.0",
    eligibleDays: "22.0",
    lopDays: "1.5",
    paidDays: "20.5",
    monthlyCtc: "120000.00",
    gross: "110141.00",
    deductions: "9692.00",
    net: "100449.00",
    employer: "1800.00",
    esiEligible: false,
    lines: PAYSLIP_LINES,
    tax: TAX,
    rulesVersion: "FY2026-27+3f9a1c2b7d4e",
    ...overrides,
  };
}

/** PayslipLine rows of a junior's payslip in Haryana: ESI on both sides, and no professional tax (Haryana has none). */
export const JUNIOR_LINES: PayslipLineView[] = [
  { kind: "earning", code: "BASIC", label: "Basic", amount: "10000.00" },
  { kind: "earning", code: "HRA", label: "House rent allowance", amount: "4000.00" },
  { kind: "earning", code: "SPECIAL", label: "Special allowance", amount: "4800.00" },
  { kind: "deduction", code: "PF_EE", label: "Provident fund", amount: "1200.00" },
  { kind: "deduction", code: "ESI_EE", label: "Employee State Insurance", amount: "141.00" },
  { kind: "employer", code: "PF_ER", label: "Employer provident fund", amount: "1200.00" },
  { kind: "employer", code: "ESI_ER", label: "Employer State Insurance", amount: "611.00" },
];

/** Payslip: a junior on ₹20,000 a month in Gurugram, below the ESI wage limit and owing no income tax. */
export function juniorPayslip(): PayslipView {
  return payslip({
    id: "slip-junior-2026-10",
    person: {
      name: "Kavya Sharma",
      code: "VRV-0518",
      title: "Support Associate",
      grade: "L1",
      department: "Operations",
      location: "Gurugram",
      state: "HR",
      structure: "Standard",
      panMasked: "XXXXXX871K",
      bankMasked: "XXXXXXXX7710",
    },
    lopDays: "0.0",
    paidDays: "22.0",
    monthlyCtc: "20000.00",
    gross: "18800.00",
    deductions: "1341.00",
    net: "17459.00",
    employer: "1811.00",
    esiEligible: true,
    lines: JUNIOR_LINES,
    tax: {
      projectedIncome: "225600.00",
      standardDeduction: "75000.00",
      taxableIncome: "150600.00",
      slabTax: "0.00",
      rebate: "0.00",
      marginalRelief: "0.00",
      surcharge: "0.00",
      cess: "0.00",
      annualTax: "0.00",
      tdsToDate: "0.00",
      monthsLeft: 6,
      tds: "0.00",
    },
  });
}

/** PayslipListItem rows, newest first. */
export const PAYSLIPS: PayslipSummaryView[] = [
  { id: "slip-2026-10", period: "2026-10", gross: "110141.00", deductions: "9692.00", net: "100449.00" },
  { id: "slip-2026-09", period: "2026-09", gross: "116667.00", deductions: "9850.00", net: "106817.00" },
  { id: "slip-2026-03", period: "2026-03", gross: "108000.00", deductions: "8100.00", net: "99900.00" },
];

/*
 * The same payroll as the API sends it, for tests that mock its requests:
 * each builder mirrors one schema of the generated client, filled from the
 * view fixtures above so both tell the same story.
 */

function refOf(actor: Actor): UserRef {
  return { id: actor.id, name: actor.name };
}

export const MEERA_REF = refOf(MEERA);
export const ROHAN_REF = refOf(ROHAN);

/** PayrollRun: October 2026, computed by Meera, with one anomaly of each severity open. */
export function apiRun(overrides: Partial<PayrollRun> = {}): PayrollRun {
  return {
    id: "run-2026-10",
    period: "2026-10",
    fy: "FY2026-27",
    status: "computed",
    version: 4,
    people: 240,
    progress_done: 240,
    progress_total: 240,
    rules_version: "FY2026-27+3f9a1c2b7d4e",
    last_error: null,
    allowed_actions: ["compute", "submit_review"],
    open_anomalies: { high: 1, medium: 1, low: 1 },
    created_at: "2026-10-28T05:00:00Z",
    created_by: MEERA_REF,
    compute_requested_at: "2026-10-28T06:00:00Z",
    computed_at: "2026-10-28T06:10:00Z",
    computed_by: MEERA_REF,
    submitted_at: null,
    submitted_by: null,
    finalized_at: null,
    finalized_by: null,
    paid_at: null,
    paid_by: null,
    ...overrides,
  };
}

/** RunSummary of the October run, from RUN_SUMMARY. */
export const API_SUMMARY: RunSummary = {
  run_id: "run-2026-10",
  period: "2026-10",
  computed_at: "2026-10-28T06:10:00Z",
  rules_version: "FY2026-27+3f9a1c2b7d4e",
  employees: RUN_TOTALS.employees,
  ctc: RUN_TOTALS.ctc,
  gross: RUN_TOTALS.gross,
  employer: RUN_TOTALS.employer,
  deductions: RUN_TOTALS.deductions,
  net: RUN_TOTALS.net,
  lop_days: RUN_TOTALS.lopDays,
  by_department: RUN_DEPARTMENTS.map((row) => ({
    department_id: row.id,
    department_name: row.name,
    employees: row.employees,
    gross: row.gross,
    deductions: row.deductions,
    net: row.net,
    employer: row.employer,
    ctc: addMoney(row.gross, row.employer),
  })),
  by_component: RUN_COMPONENTS.map((row) => ({ ...row, employees: RUN_TOTALS.employees })),
};

/** PayrollAnomaly from one of the view fixtures. */
export function apiAnomaly(view: AnomalyView, runId = "run-2026-10"): PayrollAnomaly {
  return {
    id: view.id,
    run_id: runId,
    version: view.version,
    rule: view.rule,
    severity: view.severity,
    status: view.status,
    employee: person(view.employee.name, { id: view.employee.id, code: view.employee.code }),
    details: { ...view.details },
    note: view.note,
    accepted_by: view.decidedBy ? { id: `user-${view.decidedBy.toLowerCase().replace(/\s+/g, "-")}`, name: view.decidedBy } : null,
    accepted_at: view.decidedAt,
  };
}

export const API_ANOMALIES: PayrollAnomaly[] = ANOMALIES.map((view) => apiAnomaly(view));

/** Payslip from a view fixture (Priya's October unless another is given). */
export function apiPayslip(view: PayslipView = payslip(), overrides: Partial<Payslip> = {}): Payslip {
  const tax = view.tax ?? TAX;
  return {
    id: view.id,
    run_id: "run-2026-10",
    run_status: "finalized",
    released_at: "2026-10-30T09:00:00Z",
    period: view.period,
    fy: "FY2026-27",
    employee_id: "emp-priya",
    employee_name: view.person.name,
    employee_code: view.person.code,
    title: view.person.title,
    grade: view.person.grade,
    department_id: "dept-eng",
    department_name: view.person.department,
    location_id: "loc-blr",
    location_name: view.person.location,
    state: view.person.state,
    structure_id: view.person.structure ? "struct-standard" : null,
    structure_name: view.person.structure ?? "",
    pan_masked: view.person.panMasked,
    bank_masked: view.person.bankMasked,
    working_days: view.workingDays,
    eligible_days: view.eligibleDays,
    lop_days: view.lopDays,
    paid_days: view.paidDays,
    monthly_ctc: view.monthlyCtc,
    gross: view.gross,
    deductions: view.deductions,
    net: view.net,
    employer: view.employer,
    esi_eligible: view.esiEligible,
    lines: view.lines.map((line) => ({ ...line, basis: {} })),
    tax: {
      projected_income: tax.projectedIncome,
      standard_deduction: tax.standardDeduction,
      taxable_income: tax.taxableIncome,
      slab_tax: tax.slabTax,
      rebate: tax.rebate,
      marginal_relief: tax.marginalRelief,
      surcharge: tax.surcharge,
      cess: tax.cess,
      annual_tax: tax.annualTax,
      tds_to_date: tax.tdsToDate,
      months_left: tax.monthsLeft,
      tds: tax.tds,
    },
    rules_version: view.rulesVersion,
    ...overrides,
  };
}

/** PayslipListItem rows from PAYSLIPS, Priya's, newest first. */
export const API_PAYSLIP_ITEMS: PayslipListItem[] = PAYSLIPS.map((item) => ({
  ...item,
  fy: item.period >= "2026-04" ? "FY2026-27" : "FY2025-26",
  run_id: `run-${item.period}`,
  run_status: "finalized",
  released_at: `${item.period}-28T09:00:00Z`,
  employee_id: "emp-priya",
  employee_name: "Priya Nair",
  employee_code: "VRV-0001",
  lop_days: "0.0",
  paid_days: "22.0",
}));

/** BankChangeRequest: Priya's, waiting for HR unless overridden. */
export function apiBankChange(overrides: Partial<BankChangeRequest> = {}): BankChangeRequest {
  return {
    id: "change-1",
    version: 1,
    employee_id: "emp-priya",
    account_masked: "XXXXXXXX4321",
    reason: "Moved to a new bank",
    status: "pending",
    created_at: "2026-12-09T04:30:00Z",
    decided_at: null,
    decided_by: null,
    ...overrides,
  };
}

/** A signed-in viewer: HR (Rohan unless another HR person is named), or someone in another role. */
export function viewerAs(role: Viewer["role"], who: Actor = ROHAN): Viewer {
  const payroll: Viewer["permissions"] = role === "hr" ? ["payroll.run", "payroll.finalize", "compensation.read"] : [];
  return {
    userId: who.id,
    email: `${who.name.toLowerCase().replace(/\s+/g, ".")}@example.com`,
    role,
    permissions: ["directory.read", "leave.apply", ...(role === "employee" ? [] : (["leave.approve"] as const)), ...payroll],
    employee: { id: `emp-${who.name.split(" ")[0]!.toLowerCase()}`, code: "VRV-0003", name: who.name, title: "HR Business Partner", tileColor: "#3d5bd9" },
  };
}
