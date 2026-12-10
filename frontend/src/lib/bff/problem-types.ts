/** Problem `type` identifiers the web app's own API routes answer with. */
export const PROBLEM_TYPES = {
  /** The proxy could not get an answer from the API: refused, timed out or cut off. */
  upstreamUnavailable: "urn:verve:problem:upstream-unavailable",
  /** The request itself was refused, for example a path that tries to escape the API prefix. */
  badRequest: "urn:verve:problem:bad-request",
  /** A change was sent without the CSRF header, or from another site. */
  csrfRejected: "urn:verve:problem:csrf-rejected",
  /** There is no session, or it ended and could not be renewed: sign in again. */
  sessionExpired: "urn:verve:problem:session-expired",
  /** The body of a sign-in request is not what the route expects (the API's own slug). */
  validationFailed: "urn:verve:problem:validation-failed",
  /** The server is not set up to sign anyone in (for example, no session secret). */
  internalError: "urn:verve:problem:internal-error",
} as const;
