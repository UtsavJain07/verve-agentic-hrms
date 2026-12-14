import { PROBLEM_CONTENT_TYPE, type Problem } from "@/lib/problem";

/*
 * Building blocks of the API proxy (app/api/proxy/[...path]/route.ts), kept
 * free of Next.js so each rule can be unit tested on its own.
 */

/**
 * How long an exchange with the API may take, the answer's body included.
 * An event stream gets it only until its answer starts (see fetchUpstream).
 */
export const UPSTREAM_TIMEOUT_MS = 10_000;

/**
 * How long an event stream may go quiet before the proxy ends it. A cited
 * answer can take longer than UPSTREAM_TIMEOUT_MS to write, and the API sends
 * a comment every 15 seconds while it works, so only a stream that has
 * stopped altogether goes this long without a byte.
 */
export const STREAM_IDLE_TIMEOUT_MS = 30_000;

/** Headers that keep proxies and compression from holding an event stream's events back. */
const EVENT_STREAM_HEADERS = {
  // no-transform keeps the server's compression off: compressed events would wait in a buffer.
  "cache-control": "no-store, no-transform",
  "x-accel-buffering": "no",
} as const;

/**
 * The largest request body the proxy passes on: 6 MiB, room for a 5 MiB
 * resume and the form around it. The API holds its upload routes to the same
 * limit.
 */
export const MAX_REQUEST_BODY_BYTES = 6 * 1024 * 1024;

/** Request headers the API may see. Cookies, credentials and hop-by-hop headers are never forwarded. */
export const FORWARDED_REQUEST_HEADERS = [
  "accept",
  "content-type",
  "if-match",
  "idempotency-key",
  "last-event-id",
  "x-request-id",
] as const;

/** Headers that describe one connection, not the message (RFC 9110, section 7.6.1). */
const HOP_BY_HOP_HEADERS = [
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "proxy-connection",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
];

/**
 * Response headers dropped on the way back. Cookies stay between the API and
 * the proxy. fetch has already decoded the body, so the API's encoding and
 * length headers no longer describe what the browser receives.
 */
const STRIPPED_RESPONSE_HEADERS = ["set-cookie", "content-encoding", "content-length"];

/** Statuses whose responses must not have a body. */
const NULL_BODY_STATUSES = new Set([101, 204, 205, 304]);

/** The API's address, from the server environment only; it never reaches the browser. */
export function resolveApiBaseUrl(environment: Readonly<Record<string, string | undefined>> = process.env): string {
  return (environment.API_BASE_URL || "http://localhost:8000").replace(/\/+$/, "");
}

/**
 * Encoded slashes and backslashes (%2F, %5C) and double encoding (%25) can
 * hide a path separator from the checks below, so the raw path refuses them.
 */
export function isSafeRawPath(rawPathname: string): boolean {
  return !/%(2f|5c|25)/i.test(rawPathname);
}

/** A decoded path segment that cannot climb out of the API prefix. */
export function isSafeSegment(segment: string): boolean {
  return (
    segment !== "" &&
    segment !== "." &&
    segment !== ".." &&
    !/[/\\%]/.test(segment) &&
    // Control characters have no place in a URL path.
    !/[\u0000-\u001f\u007f]/.test(segment)
  );
}

/**
 * Maps a proxy path onto the API:
 *   health/live, health/ready  ->  {base}/health/live, {base}/health/ready
 *   anything else              ->  {base}/api/v1/{path}
 * The query string is kept. Returns null when a segment is unsafe.
 */
export function buildUpstreamUrl(baseUrl: string, segments: readonly string[], search: string): string | null {
  if (segments.length === 0 || !segments.every(isSafeSegment)) {
    return null;
  }
  const path = segments.map(encodeURIComponent).join("/");
  const isHealthCheck =
    segments.length === 2 && segments[0] === "health" && (segments[1] === "live" || segments[1] === "ready");
  return `${baseUrl}${isHealthCheck ? "" : "/api/v1"}/${path}${search}`;
}

/** The chunks of a body, in order, as one buffer of `size` bytes. */
function joinChunks(chunks: readonly Uint8Array[], size: number): ArrayBuffer {
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return bytes.buffer;
}

/**
 * The request's body in memory, or null when it is larger than `limit` bytes.
 * A Content-Length over the limit is refused before a byte is read. A body
 * without one, or with a false one, is counted as it arrives and dropped as
 * soon as it passes the limit, so no more than the limit is ever held.
 */
export async function readBodyWithinLimit(request: Request, limit: number = MAX_REQUEST_BODY_BYTES): Promise<ArrayBuffer | null> {
  if (Number(request.headers.get("content-length") ?? "0") > limit) {
    return null;
  }
  if (request.body === null) {
    return new ArrayBuffer(0);
  }
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      return joinChunks(chunks, size);
    }
    size += value.byteLength;
    if (size > limit) {
      // Stops the upload rather than waiting for the rest of it.
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
}

/** Copies only the allowlisted request headers. */
export function forwardRequestHeaders(incoming: Headers): Headers {
  const outgoing = new Headers();
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = incoming.get(name);
    if (value !== null) {
      outgoing.set(name, value);
    }
  }
  return outgoing;
}

/** Copies the API's response headers, minus hop-by-hop headers, cookies and stale encoding headers. */
export function filterResponseHeaders(upstream: Headers): Headers {
  // A `Connection` header can name extra headers that are hop-by-hop for this one response.
  const namedByConnection = (upstream.get("connection") ?? "")
    .split(",")
    .map((name) => name.trim().toLowerCase())
    .filter(Boolean);
  const dropped = new Set([...HOP_BY_HOP_HEADERS, ...STRIPPED_RESPONSE_HEADERS, ...namedByConnection]);

  const outgoing = new Headers();
  upstream.forEach((value, name) => {
    if (!dropped.has(name)) {
      outgoing.append(name, value);
    }
  });
  return outgoing;
}

/** True when `headers` describe an event stream (`text/event-stream`, with or without parameters). */
export function isEventStream(headers: Headers): boolean {
  const mediaType = (headers.get("content-type") ?? "").split(";")[0] ?? "";
  return mediaType.trim().toLowerCase() === "text/event-stream";
}

/**
 * Relays the API's response; the body streams through without being
 * buffered, and an event stream's events go out as they come.
 */
export function relayResponse(upstream: Response): Response {
  const headers = filterResponseHeaders(upstream.headers);
  if (isEventStream(upstream.headers)) {
    for (const [name, value] of Object.entries(EVENT_STREAM_HEADERS)) {
      headers.set(name, value);
    }
  }
  return new Response(NULL_BODY_STATUSES.has(upstream.status) ? null : upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers,
  });
}

/**
 * `body` passed on chunk by chunk, until the upstream goes quiet: every chunk
 * starts `idleMs` afresh, and when that runs out the stream closes, so the
 * browser sees a normal end, and the upstream body is cancelled, which lets
 * its connection go. A reader that goes away cancels the upstream body too.
 */
export function endWhenIdle(body: ReadableStream<Uint8Array>, idleMs: number = STREAM_IDLE_TIMEOUT_MS): ReadableStream<Uint8Array> {
  const reader = body.getReader();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let ended = false;

  function end(): void {
    ended = true;
    clearTimeout(timer);
  }

  function restartTimer(controller: ReadableStreamDefaultController<Uint8Array>): void {
    clearTimeout(timer);
    timer = setTimeout(() => {
      end();
      controller.close();
      // The cut is the outcome, not an error: a failure to cancel changes nothing for the reader.
      void reader.cancel().catch(() => undefined);
    }, idleMs);
  }

  return new ReadableStream<Uint8Array>({
    start(controller) {
      restartTimer(controller);
    },
    async pull(controller) {
      let chunk: ReadableStreamReadResult<Uint8Array>;
      try {
        chunk = await reader.read();
      } catch (error) {
        if (!ended) {
          end();
          controller.error(error);
        }
        return;
      }
      if (ended) {
        // Cut while the chunk was on its way: the stream is closed already.
        return;
      }
      if (chunk.done) {
        end();
        controller.close();
        return;
      }
      restartTimer(controller);
      controller.enqueue(chunk.value);
    },
    cancel(reason) {
      end();
      return reader.cancel(reason);
    },
  });
}

/**
 * Fetches `url` for the proxy, giving up when `signal` aborts or the API
 * misses its deadline. The answer must start within UPSTREAM_TIMEOUT_MS, and
 * any answer but an event stream must also finish within it, body included.
 * An event stream is free of that deadline once it starts: it runs for as
 * long as it keeps sending, and ends after STREAM_IDLE_TIMEOUT_MS of quiet.
 */
export async function fetchUpstream(url: string, init: Omit<RequestInit, "signal">, signal: AbortSignal): Promise<Response> {
  const deadline = new AbortController();
  const timer = setTimeout(() => deadline.abort(new DOMException("The API did not answer in time.", "TimeoutError")), UPSTREAM_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(url, { ...init, signal: AbortSignal.any([signal, deadline.signal]) });
  } catch (error) {
    clearTimeout(timer);
    throw error;
  }
  if (response.body === null || !isEventStream(response.headers)) {
    // The deadline keeps running while the body streams through.
    return response;
  }
  clearTimeout(timer);
  return new Response(endWhenIdle(response.body), {
    status: response.status,
    statusText: response.statusText,
    headers: response.headers,
  });
}

export function problemResponse(problem: Problem): Response {
  return new Response(JSON.stringify(problem), {
    status: problem.status,
    headers: { "content-type": PROBLEM_CONTENT_TYPE, "cache-control": "no-store" },
  });
}
