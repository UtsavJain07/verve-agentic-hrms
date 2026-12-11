import { connection } from "next/server";

import { relayNotificationStream } from "@/lib/server/stream";

/**
 * GET /api/stream: the signed-in person's notifications as server-sent
 * events, relayed from the API with the session's access token (see
 * lib/server/stream.ts). It is a GET, so it needs no CSRF header.
 */
export async function GET(request: Request): Promise<Response> {
  // Per request, never at build time: every stream belongs to one person.
  await connection();
  return relayNotificationStream(request);
}
