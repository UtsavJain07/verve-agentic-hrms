import { formatDayCount } from "@/lib/time/leave";

import { addMoney, toAmount, type Money } from "./money";
import { inChartOrder, roleOfLine, type PayRole } from "./roles";
import type { LineKind, PayslipLineView, PayslipSummaryView, PayslipView } from "./views";

/*
 * A payslip arranged for reading: its lines by side, the parts of gross pay
 * for the donut, and its days in a sentence.
 */

/** One part of a whole in a chart, such as net pay or income tax. */
export interface PayPart {
  id: string;
  label: string;
  role: PayRole;
  amount: Money;
}

/** The lines of one side, in the payslip's own order. */
export function linesOf(lines: readonly PayslipLineView[], kind: LineKind): PayslipLineView[] {
  return lines.filter((line) => line.kind === kind);
}

/** The sum of some lines, to the paisa. */
export function totalOf(lines: readonly PayslipLineView[]): Money {
  return addMoney(...lines.map((line) => line.amount));
}

/** Gross pay as the donut splits it: net pay first, then each deduction in chart order. Empty lines are left out. */
export function grossParts(payslip: Pick<PayslipView, "net" | "lines">): PayPart[] {
  const deductions = inChartOrder(linesOf(payslip.lines, "deduction")).filter((line) => toAmount(line.amount) > 0);
  return [
    { id: "net", label: "Net pay", role: "net", amount: payslip.net },
    ...deductions.map((line) => ({ id: line.code, label: line.label, role: roleOfLine(line.kind, line.code), amount: line.amount })),
  ];
}

/** Gross pay in two parts, for a payslip whose lines are not loaded: net pay and all deductions together. */
export function summaryParts(payslip: Pick<PayslipSummaryView, "net" | "deductions">): PayPart[] {
  return [
    { id: "net", label: "Net pay", role: "net", amount: payslip.net },
    { id: "deductions", label: "Deductions", role: "other", amount: payslip.deductions },
  ];
}

function days(count: string, kind = ""): string {
  return `${formatDayCount(count)} ${kind}${Number(count) === 1 ? "day" : "days"}`;
}

/**
 * The month's days in a sentence: "Paid for 20.5 of 22 working days, after
 * 1.5 days of loss of pay." Someone who joined or left during the month is
 * paid for the days they were employed.
 */
export function daysSentence(payslip: Pick<PayslipView, "workingDays" | "eligibleDays" | "lopDays" | "paidDays">): string {
  const { workingDays, eligibleDays, lopDays, paidDays } = payslip;
  const lop = toAmount(lopDays) > 0 ? `, after ${days(lopDays)} of loss of pay` : "";
  if (toAmount(eligibleDays) < toAmount(workingDays)) {
    return `Employed for ${days(eligibleDays)} of the month's ${days(workingDays, "working ")}; paid for ${days(paidDays)}${lop}.`;
  }
  return `Paid for ${formatDayCount(paidDays)} of ${days(workingDays, "working ")}${lop}.`;
}
