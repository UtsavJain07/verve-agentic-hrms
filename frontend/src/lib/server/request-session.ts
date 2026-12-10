import "server-only";

import type { SentAsViewer } from "./send-as-viewer";
import { clearedSessionCookieHeader, sessionCookieHeader } from "./session-cookie";
import { SESSION_COOKIE, isSessionAlive, unsealSession, type Session } from "./session";

/* Reading the session cookie from a request, and writing changes back on the response. */

/** The value of cookie `name` in a Cookie request header, or null. */
export function readCookie(headers: Headers, name: string): string | null {
  for (const pair of (headers.get("cookie") ?? "").split(";")) {
    const separator = pair.indexOf("=");
    if (separator > 0 && pair.slice(0, separator).trim() === name) {
      return pair.slice(separator + 1).trim();
    }
  }
  return null;
}

/**
 * A Cookie request header with cookie `name` set to `value`: replaced when
 * present, added when not. Every other cookie is kept as it was.
 */
export function withCookie(cookieHeader: string | null, name: string, value: string): string {
  const others = (cookieHeader ?? "")
    .split(";")
    .map((pair) => pair.trim())
    .filter((pair) => pair !== "" && pair.slice(0, Math.max(0, pair.indexOf("="))).trim() !== name);
  return [...others, `${name}=${value}`].join("; ");
}

export interface RequestSession {
  /** The session, when the cookie opened and its refresh token is still valid. */
  session: Session | null;
  /** True when a cookie was sent but cannot be used: it should be deleted. */
  unusableCookie: boolean;
}

/**
 * The session behind a request. A missing secret means no session can be
 * read at all; the request then goes on as an anonymous one.
 */
export function readRequestSession(request: Request, secret: string | null, now: number = Date.now()): RequestSession {
  const sealed = readCookie(request.headers, SESSION_COOKIE);
  if (sealed === null || secret === null) {
    return { session: null, unusableCookie: false };
  }
  const session = unsealSession(sealed, secret);
  if (session === null || !isSessionAlive(session, now)) {
    return { session: null, unusableCookie: true };
  }
  return { session, unusableCookie: false };
}

/** Adds the Set-Cookie header that `outcome` calls for. `response` must have mutable headers. */
export function applySessionChange(
  response: Response,
  outcome: Pick<SentAsViewer, "session" | "change">,
  secret: string | null,
  request: Request,
): Response {
  if (outcome.change === "store" && outcome.session !== null && secret !== null) {
    response.headers.append("set-cookie", sessionCookieHeader(outcome.session, secret, request));
  } else if (outcome.change === "clear") {
    response.headers.append("set-cookie", clearedSessionCookieHeader(request));
  }
  return response;
}
