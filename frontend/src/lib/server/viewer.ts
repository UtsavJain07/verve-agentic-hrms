import "server-only";

import { io } from "next/cache";
import { cookies } from "next/headers";

import type { Viewer } from "@/lib/session/viewer";

import { readSessionSecretOrNull } from "./config";
import { SESSION_COOKIE, isSessionAlive, unsealSession } from "./session";

/**
 * Who is signed in, read from the session cookie while a page renders; null
 * when nobody is. It never calls the API, so it costs a cookie decryption
 * and nothing more. Reading cookies makes the caller render per request.
 */
export async function getViewer(): Promise<Viewer | null> {
  const sealed = (await cookies()).get(SESSION_COOKIE)?.value;
  // The expiry check reads the clock, so it must run per request, never in a prerender.
  await io();
  const secret = readSessionSecretOrNull();
  const session = secret === null ? null : unsealSession(sealed, secret);
  return session !== null && isSessionAlive(session) ? session.viewer : null;
}
