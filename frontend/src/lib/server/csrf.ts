import "server-only";

import { requestOrigin } from "./request-origin";

/*
 * Cross-site request forgery protection for every /api route.
 *
 * A change (POST, PUT, PATCH or DELETE) must carry both:
 *   - the header X-Verve-CSRF: 1. Another site cannot add a custom header to
 *     a request without the browser first asking this server's permission
 *     (a CORS preflight), which it never grants;
 *   - an Origin header naming this site. Browsers always send it with these
 *     methods and pages cannot fake it.
 * Reads (GET, HEAD) change nothing, so they need neither.
 */

export const CSRF_HEADER = "x-verve-csrf";

const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function isMutating(method: string): boolean {
  return MUTATING_METHODS.has(method.toUpperCase());
}

/** Why a request is refused, or null when it may go ahead. */
export function csrfViolation(request: Request): string | null {
  if (!isMutating(request.method)) {
    return null;
  }
  if (request.headers.get(CSRF_HEADER) !== "1") {
    return "The request is missing the X-Verve-CSRF header.";
  }
  const origin = request.headers.get("origin");
  if (origin === null || origin !== requestOrigin(request)) {
    return "The request did not come from this site.";
  }
  return null;
}
