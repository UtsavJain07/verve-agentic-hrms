import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import {
  UPSTREAM_TIMEOUT_MS,
  buildUpstreamUrl,
  forwardRequestHeaders,
  isSafeRawPath,
  problemResponse,
  relayResponse,
  resolveApiBaseUrl,
} from "@/lib/bff/proxy";
import { clientIpHeaders } from "@/lib/server/client-ip";
import { readBffSharedSecret, readSessionSecretOrNull } from "@/lib/server/config";
import { upstreamUnavailableProblem } from "@/lib/server/problems";
import { applySessionChange, readRequestSession } from "@/lib/server/request-session";
import { sendAsViewer, type SendWithToken } from "@/lib/server/send-as-viewer";

interface ProxyContext {
  params: Promise<{ path: string[] }>;
}

/**
 * Headers for the API: the allowlisted ones from the browser (never its
 * cookies, never an Authorization header it made up), the signed client
 * address, and the session's access token as the only credential.
 */
function upstreamHeaders(incoming: Headers, accessToken: string | null): Headers {
  const headers = forwardRequestHeaders(incoming);
  for (const [name, value] of Object.entries(clientIpHeaders(incoming, readBffSharedSecret()))) {
    headers.set(name, value);
  }
  if (accessToken !== null) {
    headers.set("authorization", `Bearer ${accessToken}`);
  }
  return headers;
}

/**
 * The browser's only door to the API (the "backend for frontend"). It maps
 * /api/proxy/<path> onto the API, forwards an allowlist of headers, adds the
 * signed-in person's access token from the session cookie (renewing it when
 * needed, see send-as-viewer.ts), streams the answer back, and turns a failed
 * upstream call into a 502 problem. Changes (POST, PUT, PATCH, DELETE) have
 * already passed the CSRF checks in src/proxy.ts.
 */
async function proxy(request: Request, { params }: ProxyContext): Promise<Response> {
  const { path } = await params;
  const { pathname, search } = new URL(request.url);
  const upstreamUrl = isSafeRawPath(pathname) ? buildUpstreamUrl(resolveApiBaseUrl(), path, search) : null;

  if (upstreamUrl === null) {
    return problemResponse({
      type: PROBLEM_TYPES.badRequest,
      title: "Bad request",
      status: 400,
      detail: "The path contains a segment the proxy does not forward.",
    });
  }

  const secret = readSessionSecretOrNull();
  const { session, unusableCookie } = readRequestSession(request, secret);
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  // API requests are small JSON documents, so the body is read whole: a retry after renewal sends it again.
  const body = hasBody ? await request.arrayBuffer() : undefined;

  const send: SendWithToken = (accessToken) =>
    fetch(upstreamUrl, {
      method: request.method,
      headers: upstreamHeaders(request.headers, accessToken),
      body: body?.slice(0),
      // A redirect is passed back to the browser, never followed to another server.
      redirect: "manual",
      cache: "no-store",
      // Gives up when the browser goes away or the 10 s budget runs out, even mid-body.
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)]),
    });

  try {
    const outcome = await sendAsViewer(session, send, request);
    // A cookie that cannot be opened (another secret, tampered, expired) is removed.
    const change = outcome.change === "keep" && unusableCookie ? "clear" : outcome.change;
    return applySessionChange(relayResponse(outcome.response), { ...outcome, change }, secret, request);
  } catch {
    return upstreamUnavailableProblem();
  }
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
