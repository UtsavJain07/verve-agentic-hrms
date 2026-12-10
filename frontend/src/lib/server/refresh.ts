import "server-only";

import type { TokenPair } from "@/lib/api/types";

import { callApi } from "./api";
import { sessionFromTokenPair, type Session } from "./session";

/*
 * Renewing a session with its refresh token.
 *
 * The API rotates refresh tokens: each one can be exchanged once, and
 * presenting a used one again later is treated as theft and ends the whole
 * session. A page often fires several requests at the same moment, and if the
 * access token has just expired, each would try to renew. So renewals are
 * "single-flight": while one exchange for a refresh token is in progress,
 * every other request with that same token waits for its result instead of
 * starting another. (The API also returns the same new tokens for a token
 * presented again within 30 seconds, which covers several server instances.)
 */

export type RefreshOutcome =
  /** New tokens: store this session. */
  | { kind: "refreshed"; session: Session }
  /** The API refused the refresh token (expired, revoked or reused): the session is over. */
  | { kind: "rejected" }
  /** No usable answer (API down, overloaded or rate limited): keep the session and try later. */
  | { kind: "unavailable" };

const inFlight = new Map<string, Promise<RefreshOutcome>>();

/** Renews `session`, sharing one exchange among every caller holding the same refresh token. */
export function refreshSession(session: Session, incoming: Request): Promise<RefreshOutcome> {
  const refreshToken = session.refresh.value;
  let exchange = inFlight.get(refreshToken);
  if (exchange === undefined) {
    exchange = exchangeRefreshToken(refreshToken, incoming).finally(() => inFlight.delete(refreshToken));
    inFlight.set(refreshToken, exchange);
  }
  return exchange;
}

/** How many renewals are in progress right now (for tests). */
export function refreshesInFlight(): number {
  return inFlight.size;
}

async function exchangeRefreshToken(refreshToken: string, incoming: Request): Promise<RefreshOutcome> {
  let response: Response;
  try {
    response = await callApi({ method: "POST", path: "/auth/refresh", body: { refresh_token: refreshToken }, incoming });
  } catch {
    return { kind: "unavailable" };
  }
  if (response.ok) {
    const pair = (await response.json()) as TokenPair;
    return { kind: "refreshed", session: sessionFromTokenPair(pair) };
  }
  await response.body?.cancel();
  // Server errors and rate limits say nothing about the token itself.
  return response.status >= 500 || response.status === 429 ? { kind: "unavailable" } : { kind: "rejected" };
}
