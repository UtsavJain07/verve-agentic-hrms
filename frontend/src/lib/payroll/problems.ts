import { describeFailure, isProblemOf } from "@/lib/problem-messages";

/*
 * Payroll's failures, worded by the messages every page shares (each payroll
 * problem type has one there), as the single line an alert shows, and which
 * of them mean the page holds an old copy.
 */

/** A failure as one sentence pair for an alert line: "Title. Detail". */
export function payrollFailureText(error: unknown): string {
  const { title, detail } = describeFailure(error);
  return `${title}. ${detail}`;
}

/** The problem types that say what was on screen is out of date, so it is read again. */
const OUT_OF_DATE = ["precondition-failed", "precondition-required", "payroll-run-state", "anomaly-not-open", "approval-decided"];

/** True when the failure means the page holds an old copy and should reload what it shows. */
export function isOutOfDate(error: unknown): boolean {
  return OUT_OF_DATE.some((slug) => isProblemOf(error, slug));
}
