import { NextResponse, type NextRequest } from "next/server";

import { safeNextPath } from "@/lib/auth/next-path";
import { readSessionSecretOrNull } from "@/lib/server/config";
import { csrfViolation } from "@/lib/server/csrf";
import { csrfProblem } from "@/lib/server/problems";
import { refreshSession } from "@/lib/server/refresh";
import { readRequestSession, withCookie } from "@/lib/server/request-session";
import { SESSION_COOKIE, needsRefresh, sealSession, type Session } from "@/lib/server/session";
import { clearedSessionCookieHeader, sealedSessionCookieHeader } from "@/lib/server/session-cookie";

/*
 * Next.js runs this file before matching requests reach a page or a route
 * handler (it was called middleware.ts before Next.js 16; it has nothing to
 * do with the /api/proxy route). It holds two gates:
 *
 *   /api/**  changes must pass the CSRF checks (see lib/server/csrf.ts);
 *   /app/**  pages need a session, otherwise the visitor is sent to sign in,
 *            and comes back to the same page afterwards.
 *
 * It also renews a page request's session when the access token is about to
 * expire. Pages read data on the server while they render, and a page cannot
 * set cookies itself, so the renewal has to happen here, before rendering.
 *
 * Both gates are early checks only. The API still authorises every request.
 */

export async function proxy(request: NextRequest): Promise<Response> {
  if (request.nextUrl.pathname.startsWith("/api/")) {
    const violation = csrfViolation(request);
    return violation === null ? NextResponse.next() : csrfProblem(violation);
  }
  return requireSession(request);
}

async function requireSession(request: NextRequest): Promise<Response> {
  const secret = readSessionSecretOrNull();
  const { session, unusableCookie } = readRequestSession(request, secret);
  if (session === null || secret === null) {
    return sendToSignIn(request, unusableCookie);
  }
  if (!needsRefresh(session)) {
    return NextResponse.next();
  }

  const outcome = await refreshSession(session, request);
  switch (outcome.kind) {
    case "refreshed":
      return continueWithSession(request, outcome.session, secret);
    case "rejected":
      // The API ended the session (expired, revoked or reused): sign in again.
      return sendToSignIn(request, true);
    case "unavailable":
      // The API is down or busy. The page still renders and shows that state; the session stays.
      return NextResponse.next();
  }
}

/**
 * Stores the renewed session in the browser, and hands it to this very
 * render too: the page's server code reads cookies from the request, which
 * still carries the old value, so the Cookie header is rewritten for it.
 */
function continueWithSession(request: NextRequest, session: Session, secret: string): NextResponse {
  const sealed = sealSession(session, secret);
  const headers = new Headers(request.headers);
  headers.set("cookie", withCookie(request.headers.get("cookie"), SESSION_COOKIE, sealed));
  const response = NextResponse.next({ request: { headers } });
  response.headers.append("set-cookie", sealedSessionCookieHeader(sealed, session, request));
  return response;
}

/**
 * Redirects to the sign-in page, which brings the visitor back here after.
 * `sessionEnded` marks a session that existed but is over (expired, from
 * another secret, or ended by the API): its cookie is cleared so it stops
 * being sent, and the sign-in page says why it appeared.
 */
function sendToSignIn(request: NextRequest, sessionEnded: boolean): NextResponse {
  const login = request.nextUrl.clone();
  login.pathname = "/login";
  login.search = "";
  login.searchParams.set("next", safeNextPath(`${request.nextUrl.pathname}${request.nextUrl.search}`));
  if (sessionEnded) {
    login.searchParams.set("reason", "expired");
  }
  const response = NextResponse.redirect(login);
  if (sessionEnded) {
    response.headers.append("set-cookie", clearedSessionCookieHeader(request));
  }
  return response;
}

export const config = {
  matcher: ["/app/:path*", "/api/:path*"],
};
