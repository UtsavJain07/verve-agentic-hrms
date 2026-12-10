import "server-only";

import { sessionExpiredProblem, upstreamUnavailableProblem } from "./problems";
import { refreshSession, type RefreshOutcome } from "./refresh";
import { needsRefresh, type Session } from "./session";

/*
 * Sending a request to the API as the signed-in person.
 *
 *   1. An access token that has expired (or is about to) is renewed first,
 *      so the request does not make a trip that is bound to fail.
 *   2. The request goes out with the access token as a Bearer token.
 *   3. If the API still answers 401, the token stopped working early (for
 *      example, the API restarted with a new key): renew once, retry once.
 *
 * When renewal is refused, the session is over: the answer becomes a 401 and
 * the cookie must be cleared. Without a session the request simply goes out
 * without a token, and the API decides what an anonymous caller may see.
 */

export type SessionChange =
  /** Keep the cookie as it is. */
  | "keep"
  /** Write `session` into the cookie: the tokens were renewed. */
  | "store"
  /** Delete the cookie: the session is over. */
  | "clear";

export interface SentAsViewer {
  /** The API's answer, or a problem written here when the session ended or the API is down. */
  response: Response;
  /** The session after the call: renewed, unchanged, or null once it is over. */
  session: Session | null;
  change: SessionChange;
}

/** Sends with the given access token, or none. Must be safe to call twice (bodies are buffered). */
export type SendWithToken = (accessToken: string | null) => Promise<Response>;

export async function sendAsViewer(session: Session | null, send: SendWithToken, incoming: Request): Promise<SentAsViewer> {
  if (session === null) {
    return { response: await sendOrProblem(send, null), session: null, change: "keep" };
  }

  let current = session;
  let change: SessionChange = "keep";
  if (needsRefresh(current)) {
    const outcome = await refreshSession(current, incoming);
    if (outcome.kind !== "refreshed") {
      return endedBy(outcome);
    }
    current = outcome.session;
    change = "store";
  }

  const first = await sendOrProblem(send, current.access.value);
  // A token renewed a moment ago is not retried: a second 401 would only repeat the first.
  if (first.status !== 401 || change === "store") {
    return { response: first, session: current, change };
  }

  await first.body?.cancel();
  const outcome = await refreshSession(current, incoming);
  if (outcome.kind !== "refreshed") {
    return endedBy(outcome);
  }
  return { response: await sendOrProblem(send, outcome.session.access.value), session: outcome.session, change: "store" };
}

/**
 * A failed send becomes a 502 problem instead of an exception, so tokens
 * renewed just before it are still written to the cookie. (The old refresh
 * token is spent once renewed; losing the new one would end the session.)
 */
async function sendOrProblem(send: SendWithToken, accessToken: string | null): Promise<Response> {
  try {
    return await send(accessToken);
  } catch {
    return upstreamUnavailableProblem();
  }
}

function endedBy(outcome: Exclude<RefreshOutcome, { kind: "refreshed" }>): SentAsViewer {
  if (outcome.kind === "rejected") {
    return { response: sessionExpiredProblem(), session: null, change: "clear" };
  }
  return { response: upstreamUnavailableProblem(), session: null, change: "keep" };
}
