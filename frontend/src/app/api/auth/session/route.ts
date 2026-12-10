import { connection } from "next/server";

import { relayResponse } from "@/lib/bff/proxy";
import type { Me } from "@/lib/api/types";
import { callApi } from "@/lib/server/api";
import { readSessionSecretOrNull } from "@/lib/server/config";
import { internalErrorProblem, sessionExpiredProblem } from "@/lib/server/problems";
import { applySessionChange, readRequestSession } from "@/lib/server/request-session";
import { sendAsViewer } from "@/lib/server/send-as-viewer";
import { clearedSessionCookieHeader } from "@/lib/server/session-cookie";
import { viewerFromMe } from "@/lib/session/viewer";

/**
 * GET /api/auth/session: who is signed in, as the API's `Me`, or a 401
 * problem. Tokens never appear in the answer. It renews the session when
 * needed, and refreshes the cookie's copy of the viewer so a changed role
 * shows up in the navigation.
 */
export async function GET(request: Request): Promise<Response> {
  // The answer depends on the visitor's cookie, so it must never be prerendered at build time.
  await connection();
  const secret = readSessionSecretOrNull();
  if (secret === null) {
    console.error("Sessions are disabled: SESSION_SECRET is missing or shorter than 32 characters.");
    return internalErrorProblem();
  }

  const { session, unusableCookie } = readRequestSession(request, secret);
  if (session === null) {
    const problem = sessionExpiredProblem();
    if (unusableCookie) {
      problem.headers.append("set-cookie", clearedSessionCookieHeader(request));
    }
    return problem;
  }

  const outcome = await sendAsViewer(
    session,
    (accessToken) => callApi({ method: "GET", path: "/auth/me", accessToken: accessToken ?? undefined, incoming: request }),
    request,
  );

  if (outcome.response.ok && outcome.session !== null) {
    const me = (await outcome.response.json()) as Me;
    const updated = { ...outcome.session, viewer: viewerFromMe(me) };
    const viewerChanged = JSON.stringify(updated.viewer) !== JSON.stringify(session.viewer);
    const change = outcome.change === "store" || viewerChanged ? "store" : "keep";
    return applySessionChange(
      Response.json(me, { headers: { "cache-control": "no-store" } }),
      { session: updated, change },
      secret,
      request,
    );
  }
  if (outcome.response.status === 401) {
    await outcome.response.body?.cancel();
    return applySessionChange(sessionExpiredProblem(), { session: null, change: "clear" }, secret, request);
  }
  return applySessionChange(relayResponse(outcome.response), outcome, secret, request);
}
