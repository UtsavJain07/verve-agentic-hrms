import "server-only";

import createClient from "openapi-fetch";
import { io } from "next/cache";
import { cookies, headers } from "next/headers";

import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import { UPSTREAM_TIMEOUT_MS, resolveApiBaseUrl } from "@/lib/bff/proxy";
import { settle, type Settled } from "@/lib/api/request";
import type { paths } from "@/lib/api/schema";
import type { Problem } from "@/lib/problem";

import { clientIpHeaders } from "./client-ip";
import { readBffSharedSecret, readSessionSecretOrNull } from "./config";
import { SESSION_COOKIE, isSessionAlive, unsealSession } from "./session";

/*
 * The API as a page's server code sees it. Pages under /app read most of
 * their data while rendering on the server, so the HTML arrives with the data
 * in it and the browser downloads no fetching code for it. Calls act as the
 * signed-in viewer: the request proxy (src/proxy.ts) has already renewed the
 * session if its access token was about to expire.
 */

export type PageApi = ReturnType<typeof createClient<paths>>;

/** Reading cookies makes the calling page render per request, never at build time. */
export async function pageApi(): Promise<PageApi> {
  const [cookieStore, incoming] = await Promise.all([cookies(), headers()]);
  // The checks below read the clock, so they must run per request, never in a prerender.
  await io();
  const secret = readSessionSecretOrNull();
  const session = secret === null ? null : unsealSession(cookieStore.get(SESSION_COOKIE)?.value, secret);

  const sent: Record<string, string> = {
    accept: "application/json",
    ...clientIpHeaders(incoming, readBffSharedSecret()),
  };
  if (session !== null && isSessionAlive(session)) {
    sent.authorization = `Bearer ${session.access.value}`;
  }

  return createClient<paths>({
    baseUrl: `${resolveApiBaseUrl()}/api/v1`,
    headers: sent,
    // Answers differ per viewer, so none is ever cached.
    cache: "no-store",
    fetch: (request) => fetch(request, { signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS) }),
  });
}

/** What a page shows when the API gave no answer at all. */
const API_UNREACHABLE: Problem = {
  type: PROBLEM_TYPES.upstreamUnavailable,
  title: "Verve's API is unreachable",
  status: 502,
  detail: "This page could not load its data. Try again in a moment, or check the system status.",
};

/** Awaits an API call made with pageApi(): its data, or the problem to show instead. */
export function load<T>(
  request: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<Settled<T>> {
  return settle(request, API_UNREACHABLE);
}
