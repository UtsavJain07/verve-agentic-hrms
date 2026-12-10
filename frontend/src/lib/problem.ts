/*
 * Problem details (RFC 9457), the error format of the API and of this web
 * app's own API routes. The fields mirror the API's `Problem` schema; `errors`
 * is only present on 422 validation failures.
 */

export const PROBLEM_CONTENT_TYPE = "application/problem+json";

export interface ProblemFieldError {
  pointer: string;
  detail: string;
}

export interface Problem {
  type: string;
  title: string;
  status: number;
  detail?: string | null;
  instance?: string | null;
  request_id?: string | null;
  errors?: ProblemFieldError[] | null;
}

export function isProblem(value: unknown): value is Problem {
  return (
    typeof value === "object" &&
    value !== null &&
    "type" in value &&
    typeof value.type === "string" &&
    "title" in value &&
    typeof value.title === "string" &&
    "status" in value &&
    typeof value.status === "number"
  );
}

/** An Error that carries a problem, so error boundaries can show its details. */
export class ProblemError extends Error {
  readonly problem: Problem;

  constructor(problem: Problem) {
    super(problem.detail ?? problem.title);
    this.name = "ProblemError";
    this.problem = problem;
  }
}

/**
 * Turns anything an error boundary catches into a problem the UI can render.
 * Server errors reach the browser without their message (Next.js hides it),
 * but they carry a `digest` that matches the server log, shown as a reference.
 */
export function toDisplayProblem(error: unknown): Problem {
  if (error instanceof ProblemError) {
    return error.problem;
  }
  const digest =
    error instanceof Error && "digest" in error && typeof error.digest === "string" ? error.digest : null;
  return {
    type: "about:blank",
    title: "Something went wrong",
    status: 500,
    detail: "This part of Verve failed to load. Trying again usually helps; if it keeps happening, check the system status.",
    request_id: digest,
  };
}
