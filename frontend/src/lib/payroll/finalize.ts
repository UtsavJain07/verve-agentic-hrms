import { sortAnomalies } from "./anomalies";
import { periodLabel, periodShortLabel } from "./period";
import type { Actor, AnomalyView } from "./views";

/*
 * Finalizing a run takes a second pair of eyes: whoever asked for its
 * compute or submitted it for review cannot finalize it; another HR user
 * must. The dialog says so with names, and asks for the month to be typed
 * before payslips go out for good.
 */

/** The two people who prepared a run. */
export interface Preparers {
  computedBy: Actor | null;
  submittedBy: Actor | null;
}

/** True when the viewer (a user id) computed or submitted the run, so may not finalize it. */
export function isPreparer(run: Preparers, viewerId: string | null): boolean {
  return viewerId !== null && (run.computedBy?.id === viewerId || run.submittedBy?.id === viewerId);
}

function nameOf(actor: Actor, viewerId: string | null, start: boolean): string {
  if (actor.id !== viewerId) {
    return actor.name;
  }
  return start ? "You" : "you";
}

/**
 * The four-eyes rule with names: "Meera Iyer computed and submitted this run;
 * another HR user must finalize it." The viewer is "you".
 */
export function fourEyesSentence(run: Preparers, viewerId: string | null): string {
  const { computedBy, submittedBy } = run;
  if (computedBy && submittedBy && computedBy.id === submittedBy.id) {
    return `${nameOf(computedBy, viewerId, true)} computed and submitted this run; another HR user must finalize it.`;
  }
  if (computedBy && submittedBy) {
    return `${nameOf(computedBy, viewerId, true)} computed this run and ${nameOf(submittedBy, viewerId, false)} submitted it; an HR user who did neither must finalize it.`;
  }
  const preparer = computedBy ?? submittedBy;
  if (preparer) {
    return `${nameOf(preparer, viewerId, true)} ${preparer === computedBy ? "computed" : "submitted"} this run; another HR user must finalize it.`;
  }
  return "Whoever computes or submits a run cannot finalize it; another HR user must.";
}

function normalised(text: string): string {
  return text.trim().replace(/\s+/g, " ").toLowerCase();
}

/** The confirmation text the dialog asks for: "October 2026". */
export function confirmationText(period: string): string {
  return periodLabel(period);
}

/** True when `typed` names the run's month: "October 2026", "Oct 2026" or "2026-10", in any case. */
export function confirmsPeriod(typed: string, period: string): boolean {
  const value = normalised(typed);
  return value !== "" && [period, periodLabel(period), periodShortLabel(period)].some((form) => normalised(form) === value);
}

/** The anomalies still open when the run is finalized (never high: those block review), most serious first. */
export function stillOpen(anomalies: readonly AnomalyView[]): AnomalyView[] {
  return sortAnomalies(anomalies.filter((anomaly) => anomaly.status === "open"));
}
