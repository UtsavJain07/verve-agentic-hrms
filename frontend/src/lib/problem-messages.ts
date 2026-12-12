import { ProblemError, type Problem } from "@/lib/problem";

/*
 * The API names each kind of failure with a problem type such as
 * "urn:verve:problem:leave-overlap". People never see those names: each one
 * has a headline here, and the API's own detail (written for people, and
 * specific to the case) goes underneath when there is one.
 */

export interface ProblemMessage {
  title: string;
  detail: string;
}

const PREFIX = "urn:verve:problem:";

const MESSAGES: Record<string, ProblemMessage> = {
  "insufficient-balance": {
    title: "Not enough leave left",
    detail: "Your balance, less requests still waiting for a decision, does not cover these days.",
  },
  "leave-overlap": {
    title: "You already have leave then",
    detail: "These dates overlap another request of yours that is waiting or approved.",
  },
  "leave-not-cancellable": {
    title: "This leave can no longer be changed that way",
    detail: "It has been decided, has started or is already over.",
  },
  "approval-not-yours": {
    title: "This decision is not yours to take",
    detail: "It waits for someone else now.",
  },
  "approval-decided": {
    title: "Already decided",
    detail: "Someone took a decision on this while you were looking at it.",
  },
  "already-clocked-in": {
    title: "You are already clocked in",
    detail: "You clocked in earlier today.",
  },
  "not-clocked-in": {
    title: "You are not clocked in",
    detail: "Clock in first, or you have already clocked out today.",
  },
  "payroll-run-exists": {
    title: "There is already a run for that month",
    detail: "Each month has one payroll run. Open the existing one instead.",
  },
  "period-not-open": {
    title: "Payroll is not open for that month",
    detail: "Runs can be created for the current or the previous month only.",
  },
  "no-rules-for-period": {
    title: "No payroll rules cover that month",
    detail: "Pay can be computed only for a financial year with a verified rules file.",
  },
  "payroll-run-state": {
    title: "The run has moved on",
    detail: "Its status changed, so that step is not available now. Reload to see where it stands.",
  },
  "open-anomalies": {
    title: "Some checks still need a look",
    detail: "Fix or accept the run's high-severity anomalies first.",
  },
  "rules-changed": {
    title: "The payroll rules have changed",
    detail: "The run was computed under an earlier rules file. Compute it again before going on.",
  },
  "four-eyes": {
    title: "Someone else must finalize this run",
    detail: "The person who computed or submitted a run cannot also finalize it.",
  },
  "anomaly-not-open": {
    title: "This anomaly is already settled",
    detail: "It was accepted or fixed while you were looking.",
  },
  "record-final": {
    title: "This record is final",
    detail: "Finalized payroll records cannot be changed.",
  },
  "structure-invalid": {
    title: "That salary structure does not add up",
    detail: "Basic and allowances must fit inside the CTC.",
  },
  "compensation-date": {
    title: "Choose another date for this pay change",
    detail: "It must be on or after the joining date, and no earlier than the first day of last month.",
  },
  "bank-change-pending": {
    title: "A bank change is already waiting",
    detail: "HR has to decide it, or you can cancel it, before you ask for another.",
  },
  "unknown-grade": {
    title: "That grade is not on the ladder",
    detail: "Choose one of the company's grades.",
  },
  "cycle-state": {
    title: "The review cycle has moved on",
    detail: "Its status changed, so that step is not available now.",
  },
  "review-state": {
    title: "This review has moved on",
    detail: "The self review comes first, and a submitted review cannot be changed.",
  },
  "not-your-review": {
    title: "This review is not yours to write",
    detail: "Only the person being reviewed writes the self review.",
  },
  "ninebox-out-of-scope": {
    title: "This person is outside your calibration",
    detail: "You can place people in your own team, and never yourself.",
  },
  "announcement-state": {
    title: "The announcement has moved on",
    detail: "Its status changed, so that step is not available now. A published post keeps its audience and priority.",
  },
  "audience-invalid": {
    title: "That audience does not exist",
    detail: "Choose departments or locations from the list.",
  },
  "publish-in-past": {
    title: "Pick a later time",
    detail: "A scheduled post must go out at least a minute from now.",
  },
  "validation-failed": {
    title: "Some details need another look",
    detail: "Check what you entered and try again.",
  },
  conflict: {
    title: "That clashes with something else",
    detail: "Another record is in the way. Reload and try again.",
  },
  forbidden: {
    title: "This is not part of your role",
    detail: "Your role does not allow this.",
  },
  "not-found": {
    title: "It is no longer there",
    detail: "It may have been removed. Reload the page.",
  },
  "precondition-required": {
    title: "This needs a fresh copy first",
    detail: "Reload the page and try again.",
  },
  "precondition-failed": {
    title: "This changed while you were looking",
    detail: "Someone else changed it first. It has been reloaded: check it and try again.",
  },
  "session-expired": {
    title: "Your session has ended",
    detail: "Sign in again to continue.",
  },
  "upstream-unavailable": {
    title: "Verve's API is unreachable",
    detail: "Try again in a moment, or check the system status.",
  },
  offline: {
    title: "Connection lost",
    detail: "Your browser could not reach Verve. Check your connection and try again.",
  },
};

/** "leave-overlap" for "urn:verve:problem:leave-overlap"; null for other kinds of type. */
export function problemSlug(type: string): string | null {
  return type.startsWith(PREFIX) ? type.slice(PREFIX.length) : null;
}

/** True when `error` is the API's problem of the kind `slug`. */
export function isProblemOf(error: unknown, slug: string): boolean {
  return error instanceof ProblemError && problemSlug(error.problem.type) === slug;
}

/**
 * A problem in plain words: a headline for its kind, and the most specific
 * explanation available. Field errors of a validation failure are listed.
 */
export function describeProblem(problem: Problem): ProblemMessage {
  const known = MESSAGES[problemSlug(problem.type) ?? ""];
  const fieldDetails = (problem.errors ?? []).map((error) => error.detail).filter(Boolean);
  const detail = fieldDetails.length > 0 ? fieldDetails.join(" ") : problem.detail || known?.detail || "Try again in a moment.";
  return { title: known?.title ?? problem.title, detail };
}

/** describeProblem() for anything a request can throw. */
export function describeFailure(error: unknown): ProblemMessage {
  if (error instanceof ProblemError) {
    return describeProblem(error.problem);
  }
  return { title: "Something went wrong", detail: "Nothing was changed. Try again in a moment." };
}
