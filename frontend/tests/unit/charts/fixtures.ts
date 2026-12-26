import type { ChartData, ChartSpec, ResultCell, ResultColumn } from "@/lib/charts/spec";

/*
 * Chart fixtures shaped like the analytics API's answers: one per chart
 * type, with the views' own column names. Numbers are made up for the tests.
 */

function data(spec: ChartSpec, columns: ResultColumn[], rows: ResultCell[][]): ChartData {
  return { spec, columns, rows };
}

/** Leavers by department over two quarters. */
export const attritionBar = data(
  { type: "bar", title: "Leavers by department", x: "department", y: ["leavers"], unit: "count" },
  [
    { name: "department", kind: "text" },
    { name: "leavers", kind: "number" },
  ],
  [
    ["Engineering", 1],
    ["Finance", 1],
  ],
);

/** Headcount at each month's end. */
export const headcountLine = data(
  { type: "line", title: "Headcount by month", x: "month", y: ["headcount"], unit: "count" },
  [
    { name: "month", kind: "date" },
    { name: "headcount", kind: "number" },
  ],
  [
    ["2026-05-01", 142],
    ["2026-06-01", 145],
    ["2026-07-01", 147],
    ["2026-08-01", 148],
    ["2026-09-01", 150],
    ["2026-10-01", 150],
  ],
);

/** Payroll cost by month, two measures. */
export const payrollArea = data(
  { type: "area", title: "Payroll cost by month", x: "month", y: ["gross", "employer"], unit: "inr" },
  [
    { name: "month", kind: "date" },
    { name: "gross", kind: "number" },
    { name: "employer", kind: "number" },
  ],
  [
    ["2026-08-01", 21_450_000, 1_820_000],
    ["2026-09-01", 21_600_000, 1_835_000],
    ["2026-10-01", 21_900_000, 1_860_000],
  ],
);

/** Leave days by month, split by leave type (long rows). */
export const leaveStacked = data(
  { type: "stacked_bar", title: "Leave days by month and type", x: "month", y: ["days"], series: "leave_type", unit: "days" },
  [
    { name: "month", kind: "date" },
    { name: "leave_type", kind: "text" },
    { name: "days", kind: "number" },
  ],
  [
    ["2026-08-01", "Casual", 12],
    ["2026-08-01", "Sick", 4.5],
    ["2026-09-01", "Casual", 9],
    ["2026-09-01", "Sick", 6],
    ["2026-09-01", "Earned", 10],
  ],
);

/** Headcount split by location. */
export const locationPie = data(
  { type: "pie", title: "Headcount by location", x: "location", y: ["headcount"], unit: "count" },
  [
    { name: "location", kind: "text" },
    { name: "headcount", kind: "number" },
  ],
  [
    ["Bengaluru", 90],
    ["Pune", 40],
    ["Remote", 20],
  ],
);

/** One number. */
export const headcountKpi = data(
  { type: "kpi", title: "Headcount today", y: ["headcount"], unit: "count" },
  [{ name: "headcount", kind: "number" }],
  [[150]],
);

/** A table the API fell back to, with its reason. */
export const fallbackTable = data(
  { type: "table", title: "People by grade", fallback_reason: "A ring cannot show more than eight slices." },
  [
    { name: "grade", kind: "text" },
    { name: "headcount", kind: "number" },
  ],
  [
    ["L1", 20],
    ["L2", 35],
  ],
);

/** Every fixture above, by its type. */
export const EVERY_TYPE = {
  bar: attritionBar,
  line: headcountLine,
  area: payrollArea,
  stacked_bar: leaveStacked,
  pie: locationPie,
  kpi: headcountKpi,
  table: fallbackTable,
} as const;

/** The same rows under another spec. */
export function withSpec(base: ChartData, spec: Partial<ChartSpec>): ChartData {
  return { ...base, spec: { ...base.spec, ...spec } };
}
