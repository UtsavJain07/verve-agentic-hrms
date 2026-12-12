/*
 * Payroll periods: a calendar month written "2026-10", as the API names runs
 * and payslips. The financial year runs April to March, so October 2026 and
 * February 2027 both belong to "2026-27". Dates are handled in UTC so a month
 * never shifts in a browser east or west of the company.
 */

const PERIOD = /^(\d{4})-(0[1-9]|1[0-2])$/;

const LONG = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
const SHORT = new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
const MONTH_ONLY = new Intl.DateTimeFormat("en-GB", { month: "long", timeZone: "UTC" });

/** True for a well-formed period such as "2026-10". */
export function isPeriod(value: string): boolean {
  return PERIOD.test(value);
}

function parts(period: string): { year: number; month: number } | null {
  const match = PERIOD.exec(period);
  return match ? { year: Number(match[1]), month: Number(match[2]) } : null;
}

function firstDay(period: string): number | null {
  const parsed = parts(period);
  return parsed ? Date.UTC(parsed.year, parsed.month - 1, 1) : null;
}

/** "October 2026"; anything that is not a period comes back unchanged. */
export function periodLabel(period: string): string {
  const day = firstDay(period);
  return day === null ? period : LONG.format(day);
}

/** "Oct 2026". */
export function periodShortLabel(period: string): string {
  const day = firstDay(period);
  return day === null ? period : SHORT.format(day);
}

/** "October". */
export function monthName(period: string): string {
  const day = firstDay(period);
  return day === null ? period : MONTH_ONLY.format(day);
}

/** The period a date ("2026-10-14") falls in: "2026-10". */
export function periodOf(isoDate: string): string {
  return isoDate.slice(0, 7);
}

/** The month before: "2026-01" → "2025-12". */
export function previousPeriod(period: string): string {
  const parsed = parts(period);
  if (!parsed) {
    return period;
  }
  const year = parsed.month === 1 ? parsed.year - 1 : parsed.year;
  const month = parsed.month === 1 ? 12 : parsed.month - 1;
  return `${year}-${String(month).padStart(2, "0")}`;
}

/** The financial year (April to March) a period belongs to: "2026-10" and "2027-02" → "2026-27". */
export function financialYearOf(period: string): string {
  const parsed = parts(period);
  if (!parsed) {
    return period;
  }
  const start = parsed.month >= 4 ? parsed.year : parsed.year - 1;
  return `${start}-${String((start + 1) % 100).padStart(2, "0")}`;
}

/** The financial year as the API names it, for rules files and runs: "2026-10" → "FY2026-27". */
export function financialYearCode(period: string): string {
  return `FY${financialYearOf(period)}`;
}
