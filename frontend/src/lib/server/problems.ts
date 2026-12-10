import "server-only";

import { problemResponse } from "@/lib/bff/proxy";
import { PROBLEM_TYPES } from "@/lib/bff/problem-types";

/* The problem+json answers this server writes itself, rather than relaying from the API. */

/** 401: no session, or it ended and could not be renewed. */
export function sessionExpiredProblem(): Response {
  return problemResponse({
    type: PROBLEM_TYPES.sessionExpired,
    title: "Signed out",
    status: 401,
    detail: "Your session has ended. Sign in again to continue.",
  });
}

/** 502: the API gave no answer. */
export function upstreamUnavailableProblem(): Response {
  return problemResponse({
    type: PROBLEM_TYPES.upstreamUnavailable,
    title: "API unavailable",
    status: 502,
    detail: "The web app could not reach the Verve API.",
  });
}

/** 403: a change that failed the CSRF checks (see csrf.ts). */
export function csrfProblem(detail: string): Response {
  return problemResponse({ type: PROBLEM_TYPES.csrfRejected, title: "Request refused", status: 403, detail });
}

/** 422: a sign-in body that is not the expected shape. */
export function invalidBodyProblem(detail: string): Response {
  return problemResponse({ type: PROBLEM_TYPES.validationFailed, title: "Invalid request", status: 422, detail });
}

/**
 * 500 without details: the server is misconfigured (for example, no session
 * secret). The reason goes to the server log only; visitors learn nothing
 * about the setup.
 */
export function internalErrorProblem(): Response {
  return problemResponse({ type: PROBLEM_TYPES.internalError, title: "Internal server error", status: 500 });
}
