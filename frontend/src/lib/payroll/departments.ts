import { addMoney, toAmount, type Money } from "./money";
import type { DepartmentPayView } from "./views";

/*
 * A run per department, measured three ways: gross pay, net pay, or the cost
 * to the company (gross pay plus the employer's contributions).
 */

export type DepartmentMetric = "gross" | "net" | "cost";

export const METRIC_LABELS: Record<DepartmentMetric, string> = {
  gross: "Gross pay",
  net: "Net pay",
  cost: "Cost",
};

/** The department's amount for `metric`, exact. */
export function metricOf(row: DepartmentPayView, metric: DepartmentMetric): Money {
  switch (metric) {
    case "gross":
      return row.gross;
    case "net":
      return row.net;
    case "cost":
      return addMoney(row.gross, row.employer);
  }
}

export interface RankedDepartment {
  row: DepartmentPayView;
  amount: Money;
  /** The bar's length, from 0 to 1, against the largest department. */
  fraction: number;
  /** Its share of all departments together, from 0 to 1. */
  share: number;
}

/** Departments largest first for `metric`; ties keep their names in order. */
export function rankDepartments(rows: readonly DepartmentPayView[], metric: DepartmentMetric): RankedDepartment[] {
  const measured = rows.map((row) => ({ row, amount: metricOf(row, metric) }));
  const values = measured.map(({ amount }) => Math.max(0, toAmount(amount) || 0));
  const largest = Math.max(0, ...values);
  const total = values.reduce((sum, value) => sum + value, 0);
  return measured
    .map((item, index) => ({
      ...item,
      fraction: largest > 0 ? values[index]! / largest : 0,
      share: total > 0 ? values[index]! / total : 0,
    }))
    .sort((a, b) => b.fraction - a.fraction || a.row.name.localeCompare(b.row.name));
}
