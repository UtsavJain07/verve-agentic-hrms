import { isProblem, ProblemError, type Problem } from "@/lib/problem";

/*
 * Small helpers that turn openapi-fetch results into what TanStack Query
 * wants: the data, or a thrown ProblemError that error views can render.
 */

interface FetchResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

function unexpectedAnswer(status: number): Problem {
  return {
    type: "about:blank",
    title: "Unexpected answer",
    status,
    detail: `The API answered with HTTP ${status} and no problem details.`,
  };
}

/** No HTTP answer at all: the network is down, or the browser blocked the request. */
export const OFFLINE_PROBLEM: Problem = {
  type: "urn:verve:problem:offline",
  title: "Connection lost",
  status: 0,
  detail: "The browser could not reach Verve. Check your connection and try again.",
};

/**
 * Awaits a request and returns its data. Failures throw a ProblemError: the
 * API's problem document when there is one, otherwise a generic one.
 */
export async function unwrap<T>(request: Promise<FetchResult<T>>): Promise<T> {
  let result: FetchResult<T>;
  try {
    result = await request;
  } catch {
    throw new ProblemError(OFFLINE_PROBLEM);
  }
  const { data, error, response } = result;
  if (response.ok) {
    // 204 No Content has no body; callers that expect one never get a 204.
    return data as T;
  }
  throw new ProblemError(isProblem(error) ? error : unexpectedAnswer(response.status));
}

/** The outcome of a request, for code that renders failures instead of throwing them. */
export type Settled<T> = { ok: true; data: T } | { ok: false; problem: Problem };

/**
 * Like unwrap(), but returns failures instead of throwing them. `unreachable`
 * is the problem to report when no answer came back at all.
 */
export async function settle<T>(request: Promise<FetchResult<T>>, unreachable: Problem = OFFLINE_PROBLEM): Promise<Settled<T>> {
  try {
    return { ok: true, data: await unwrap(request) };
  } catch (error) {
    const problem = error instanceof ProblemError ? error.problem : OFFLINE_PROBLEM;
    return { ok: false, problem: problem === OFFLINE_PROBLEM ? unreachable : problem };
  }
}

/** The status of a failure, or null for errors that are not problems. */
export function problemStatus(error: unknown): number | null {
  return error instanceof ProblemError ? error.problem.status : null;
}

/** The If-Match value for a resource at `version`: the API's ETags are its version, quoted. */
export function ifMatch(version: number): string {
  return `"${version}"`;
}

/** A fresh Idempotency-Key, so a create that is retried (or double-clicked) happens once. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}
