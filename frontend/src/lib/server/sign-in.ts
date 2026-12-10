import "server-only";

import { relayResponse } from "@/lib/bff/proxy";
import type { TokenPair } from "@/lib/api/types";

import { callApi } from "./api";
import { upstreamUnavailableProblem } from "./problems";
import { readRequestSession } from "./request-session";
import { sessionCookieHeader } from "./session-cookie";
import { sessionFromTokenPair } from "./session";

/*
 * Signing in and out at the API, shared by the /api/auth route handlers.
 * The browser only ever learns who signed in: the tokens go into the sealed
 * cookie and nowhere else.
 */

/** Reads a JSON body, or null when there is none or it does not parse. */
export async function readJsonBody(request: Request): Promise<unknown> {
  try {
    return (await request.json()) as unknown;
  } catch {
    return null;
  }
}

/**
 * Sends a sign-in (`/auth/login` or `/auth/persona`) to the API. On success
 * the new session goes into the cookie and the answer is the API's `Me`; any
 * problem from the API (wrong password, too many attempts, personas switched
 * off) is passed through unchanged.
 */
export async function signIn(request: Request, secret: string, path: "/auth/login" | "/auth/persona", body: unknown): Promise<Response> {
  let upstream: Response;
  try {
    upstream = await callApi({ method: "POST", path, body, incoming: request });
  } catch {
    return upstreamUnavailableProblem();
  }
  if (!upstream.ok) {
    return relayResponse(upstream);
  }

  const pair = (await upstream.json()) as TokenPair;
  // This browser's earlier session, if any, is replaced, so it is ended rather than left valid.
  const previous = readRequestSession(request, secret).session;
  if (previous !== null) {
    await revokeRefreshToken(previous.refresh.value, request);
  }

  const response = Response.json(pair.user, { headers: { "cache-control": "no-store" } });
  response.headers.append("set-cookie", sessionCookieHeader(sessionFromTokenPair(pair), secret, request));
  return response;
}

/** Ends a session at the API. Best effort: the cookie is removed whatever the API says. */
export async function revokeRefreshToken(refreshToken: string, request: Request): Promise<void> {
  try {
    const response = await callApi({ method: "POST", path: "/auth/logout", body: { refresh_token: refreshToken }, incoming: request });
    await response.body?.cancel();
  } catch {
    // Unreachable API: the refresh token simply expires on its own.
  }
}
