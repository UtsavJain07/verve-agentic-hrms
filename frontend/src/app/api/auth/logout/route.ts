import { readSessionSecretOrNull } from "@/lib/server/config";
import { readRequestSession } from "@/lib/server/request-session";
import { clearedSessionCookieHeader } from "@/lib/server/session-cookie";
import { revokeRefreshToken } from "@/lib/server/sign-in";

/**
 * POST /api/auth/logout: ends the session at the API (best effort) and
 * removes the cookie. Always 204, even without a session, so signing out
 * twice is harmless. The CSRF checks in src/proxy.ts run first.
 */
export async function POST(request: Request): Promise<Response> {
  const { session } = readRequestSession(request, readSessionSecretOrNull());
  if (session !== null) {
    await revokeRefreshToken(session.refresh.value, request);
  }
  const response = new Response(null, { status: 204, headers: { "cache-control": "no-store" } });
  response.headers.append("set-cookie", clearedSessionCookieHeader(request));
  return response;
}
