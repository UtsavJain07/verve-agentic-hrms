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
