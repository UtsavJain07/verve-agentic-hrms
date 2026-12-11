import "server-only";

import { forwardRequestHeaders, relayResponse, resolveApiBaseUrl } from "@/lib/bff/proxy";

import { clientIpHeaders } from "./client-ip";
import { readBffSharedSecret, readSessionSecretOrNull } from "./config";
import { sessionExpiredProblem } from "./problems";
import { applySessionChange, readRequestSession } from "./request-session";
import { sendAsViewer, type SendWithToken } from "./send-as-viewer";

/*
 * The notification stream, relayed from the API to the browser.
 *
 * The browser cannot hold the access token, so it opens /api/stream on this
 * server, which checks the session cookie, renews the token when needed (as
 * the API proxy does) and opens the API's own stream with it. The answer then
 * streams through untouched for as long as the API keeps it open (it closes
 * each stream after ten minutes, and the browser reconnects).
 *
 * Unlike the API proxy there is no deadline for the whole exchange, only for
 * the API to start answering: a stream is meant to stay open. When the
 * browser goes away, the request's signal aborts the API call too.
 */

/** How long the API may take to start answering. */
export const STREAM_CONNECT_TIMEOUT_MS = 10_000;

/** Headers that keep proxies and compression from holding events back. */
const EVENT_STREAM_HEADERS = {
  "content-type": "text/event-stream; charset=utf-8",
  // no-transform keeps the server's compression off this response: compressed events would wait in a buffer.
  "cache-control": "no-store, no-transform",
  "x-accel-buffering": "no",
} as const;

function streamHeaders(incoming: Headers, accessToken: string | null): Headers {
  const headers = forwardRequestHeaders(incoming);
  headers.set("accept", "text/event-stream");
  for (const [name, value] of Object.entries(clientIpHeaders(incoming, readBffSharedSecret()))) {
    headers.set(name, value);
  }
  if (accessToken !== null) {
    headers.set("authorization", `Bearer ${accessToken}`);
  }
  return headers;
}

/**
 * Fetches `url`, giving up if no answer has started within the connect
 * timeout or when `signal` aborts. Once the answer has started, only
 * `signal` can end it.
 */
async function fetchWithConnectTimeout(url: string, init: RequestInit, signal: AbortSignal): Promise<Response> {
  const connect = new AbortController();
  const timer = setTimeout(() => connect.abort(), STREAM_CONNECT_TIMEOUT_MS);
  try {
    return await fetch(url, { ...init, signal: AbortSignal.any([signal, connect.signal]) });
  } finally {
    clearTimeout(timer);
  }
}

function isEventStream(response: Response): boolean {
  return (response.headers.get("content-type") ?? "").startsWith("text/event-stream");
}

/** Answers GET /api/stream: the signed-in person's notification stream, or a problem. */
export async function relayNotificationStream(request: Request): Promise<Response> {
  const secret = readSessionSecretOrNull();
  const { session, unusableCookie } = readRequestSession(request, secret);
  if (session === null) {
    // Nobody to stream for. A cookie that cannot be used is removed on the way.
    return applySessionChange(sessionExpiredProblem(), { session: null, change: unusableCookie ? "clear" : "keep" }, secret, request);
  }

  const url = `${resolveApiBaseUrl()}/api/v1/stream`;
  const send: SendWithToken = (accessToken) =>
    fetchWithConnectTimeout(
      url,
      { headers: streamHeaders(request.headers, accessToken), cache: "no-store", redirect: "manual" },
      request.signal,
    );

  const outcome = await sendAsViewer(session, send, request);
  const upstream = outcome.response;
  const response =
    upstream.ok && upstream.body !== null && isEventStream(upstream)
      ? new Response(upstream.body, { status: 200, headers: EVENT_STREAM_HEADERS })
      : relayResponse(upstream);
  return applySessionChange(response, outcome, secret, request);
}
