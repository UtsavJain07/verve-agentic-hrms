import { isProblemOf } from "@/lib/problem-messages";

import { financialYearOf, periodLabel, periodOf, previousPeriod } from "./period";

/*
 * Which months a new run can be started for: this month and the one before
 * (in the company's time), each only once, and only when a payroll rules
 * file covers its financial year. The API checks all of it again; the
 * dialog says it first, with the reason, instead of failing on send.
 */

/** Whether a rules file covers a financial year: still being read, yes, no, or not known (the check itself failed). */
export type RulesCoverage = "checking" | "covered" | "missing" | "unknown";

/** What the rules request's outcome says about coverage. */
export function coverageOf(state: { isPending: boolean; isError: boolean; error: unknown }): RulesCoverage {
  if (state.isPending) {
    return "checking";
  }
  if (!state.isError) {
    return "covered";
  }
  return isProblemOf(state.error, "not-found") || isProblemOf(state.error, "no-rules-for-period") ? "missing" : "unknown";
}

/** The months a run can be started for, newest first: today's month and the one before. */
export function openPeriods(today: string): [string, string] {
  const current = periodOf(today);
  return [current, previousPeriod(current)];
}

export interface MonthChoice {
  period: string;
  /** The month's run, when it has one already. */
  existingId: string | null;
  /** Why the month cannot be chosen now, or null when it can. */
  reason: string | null;
}

/** One month as the dialog offers it. */
export function monthChoice(period: string, runs: readonly { id: string; period: string }[], coverage: RulesCoverage): MonthChoice {
  const existing = runs.find((run) => run.period === period);
  if (existing) {
    return { period, existingId: existing.id, reason: `${periodLabel(period)} already has a run.` };
  }
  if (coverage === "missing") {
    return { period, existingId: null, reason: `No payroll rules cover the financial year ${financialYearOf(period)} yet.` };
  }
  if (coverage === "checking") {
    return { period, existingId: null, reason: "Checking the payroll rules…" };
  }
  return { period, existingId: null, reason: null };
}
