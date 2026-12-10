import "server-only";

import { UPSTREAM_TIMEOUT_MS, resolveApiBaseUrl } from "@/lib/bff/proxy";

import { clientIpHeaders } from "./client-ip";
import { readBffSharedSecret } from "./config";

/*
 * Calls this server makes to the API on its own behalf: signing in, renewing
 * and ending sessions, and reading who is signed in. (Calls the browser asks
 * for go through the proxy route instead.)
 */

interface ApiCall {
  method: "GET" | "POST";
  /** A path under /api/v1, such as "/auth/login". */
  path: string;
  /** Sent as JSON. */
  body?: unknown;
  /** Sent as a Bearer token. */
  accessToken?: string;
  /** The browser's request this call serves: its address and user agent go along. */
  incoming: Request;
}

/** Throws only when no answer came back at all (unreachable, or slower than the time limit). */
export function callApi({ method, path, body, accessToken, incoming }: ApiCall): Promise<Response> {
  const headers = new Headers({
    accept: "application/json",
    ...clientIpHeaders(incoming.headers, readBffSharedSecret()),
  });
  // The API keeps the user agent with each session so people can tell their devices apart.
  const userAgent = incoming.headers.get("user-agent");
  if (userAgent) {
    headers.set("user-agent", userAgent);
  }
  if (body !== undefined) {
    headers.set("content-type", "application/json");
  }
  if (accessToken) {
    headers.set("authorization", `Bearer ${accessToken}`);
  }
  return fetch(`${resolveApiBaseUrl()}/api/v1${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
  });
}
