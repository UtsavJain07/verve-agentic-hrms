/** Problem `type` identifiers the web app's own API routes answer with. */
export const PROBLEM_TYPES = {
  /** The proxy could not get an answer from the API: refused, timed out or cut off. */
  upstreamUnavailable: "urn:verve:problem:upstream-unavailable",
  /** The request itself was refused, for example a path that tries to escape the API prefix. */
  badRequest: "urn:verve:problem:bad-request",
} as const;
