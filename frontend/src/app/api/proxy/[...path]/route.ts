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

interface ProxyContext {
  params: Promise<{ path: string[] }>;
}

/**
 * The browser's only door to the API (the "backend for frontend"). It maps
 * /api/proxy/<path> onto the API, forwards an allowlist of headers, streams
 * the answer back, and turns a failed upstream call into a 502 problem.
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

  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  try {
    const upstream = await fetch(upstreamUrl, {
      method: request.method,
      headers: forwardRequestHeaders(request.headers),
      // API requests are small JSON documents, so the body is read whole before forwarding.
      body: hasBody ? await request.arrayBuffer() : undefined,
      // A redirect is passed back to the browser, never followed to another server.
      redirect: "manual",
      cache: "no-store",
      // Gives up when the browser goes away or the 10 s budget runs out, even mid-body.
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)]),
    });
    return relayResponse(upstream);
  } catch {
    return problemResponse({
      type: PROBLEM_TYPES.upstreamUnavailable,
      title: "API unavailable",
      status: 502,
      detail: "The web app could not reach the Verve API.",
    });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
