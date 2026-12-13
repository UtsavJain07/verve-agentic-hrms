import "server-only";

import createClient from "openapi-fetch";
import { connection } from "next/server";

import { UPSTREAM_TIMEOUT_MS, resolveApiBaseUrl } from "@/lib/bff/proxy";
import type { paths } from "@/lib/api/schema";

/*
 * The API as a public page's server code sees it, for pages anyone may open
 * without signing in, such as the careers pages. Unlike pageApi(), it never
 * reads the visitor's cookies or headers, so no session, token or address
 * leaves this server with these calls: the API answers as it would to anyone.
 */

export type PublicApi = ReturnType<typeof createClient<paths>>;

/**
 * An anonymous client for the API. It waits for a real request first, so a
 * page's prerendered shell never calls the API at build time: call it inside
 * the Suspense boundary that streams the data in.
 */
export async function publicApi(): Promise<PublicApi> {
  await connection();
  return createClient<paths>({
    baseUrl: `${resolveApiBaseUrl()}/api/v1`,
    headers: { accept: "application/json" },
    // Open jobs change while the page is up, so every visit asks again.
    cache: "no-store",
    fetch: (request) => fetch(request, { signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS) }),
  });
}
