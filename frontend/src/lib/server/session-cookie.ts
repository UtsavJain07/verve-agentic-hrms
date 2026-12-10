import "server-only";

import { isLocalHttp } from "./request-origin";
import { SESSION_COOKIE, sealSession, type Session } from "./session";

/*
 * Writing the session cookie. The flags are the security of the design:
 *   HttpOnly      browser JavaScript can never read it
 *   SameSite=Lax  other sites cannot send it along with their requests
 *   Path=/        the pages and the /api routes both receive it
 *   Secure        https only, except plain http on this machine
 * It lives as long as the refresh token inside it.
 */

function serialize(value: string, maxAgeSeconds: number, request: Request): string {
  const attributes = [`${SESSION_COOKIE}=${value}`, "Path=/", `Max-Age=${maxAgeSeconds}`, "HttpOnly", "SameSite=Lax"];
  if (!isLocalHttp(request)) {
    attributes.push("Secure");
  }
  return attributes.join("; ");
}

/** The Set-Cookie value that stores `session` for the browser behind `request`. */
export function sessionCookieHeader(session: Session, secret: string, request: Request, now: number = Date.now()): string {
  return sealedSessionCookieHeader(sealSession(session, secret), session, request, now);
}

/** The same, for a session that is already sealed (so one sealed value can serve twice). */
export function sealedSessionCookieHeader(sealed: string, session: Session, request: Request, now: number = Date.now()): string {
  const maxAgeSeconds = Math.max(0, Math.floor((session.refresh.expiresAt - now) / 1000));
  return serialize(sealed, maxAgeSeconds, request);
}

/** The Set-Cookie value that removes the session cookie. */
export function clearedSessionCookieHeader(request: Request): string {
  return serialize("", 0, request);
}
