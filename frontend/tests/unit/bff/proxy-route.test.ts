// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DELETE, GET, POST, PUT } from "@/app/api/proxy/[...path]/route";
import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import { MAX_REQUEST_BODY_BYTES, STREAM_IDLE_TIMEOUT_MS, UPSTREAM_TIMEOUT_MS } from "@/lib/bff/proxy";
import { unsealSession } from "@/lib/server/session";

import {
  NOW,
  TEST_BFF_SECRET,
  TEST_SESSION_SECRET,
  cookieHeader,
  expiredAccessSession,
  sealedValueOf,
  session,
  tokenPair,
} from "../../support/session";

const fetchMock = vi.fn<typeof fetch>();

function call(handler: typeof GET, path: string[], url: string, init?: RequestInit) {
  return handler(new Request(url, init), { params: Promise.resolve({ path }) });
}

/** The calls the route made to a given API path, in order. */
function callsTo(pathname: string) {
  return fetchMock.mock.calls.filter(([url]) => new URL(String(url)).pathname === pathname);
}

const MIB = 1024 * 1024;

/**
 * A signed-in upload that streams in chunks of `sizes` bytes, with no
 * Content-Length unless `headers` adds one. `source` says how many chunks
 * were read and whether the reader gave up on the rest.
 */
function streamedUpload(
  sizes: readonly number[],
  headers: Record<string, string> = {},
): { init: RequestInit & { duplex: "half" }; source: { read: number; cancelled: boolean } } {
  const source = { read: 0, cancelled: false };
  const body = new ReadableStream<Uint8Array>(
    {
      pull(controller) {
        const size = sizes[source.read];
        if (size === undefined) {
          controller.close();
          return;
        }
        source.read += 1;
        controller.enqueue(new Uint8Array(size).fill(0x61));
      },
      cancel() {
        source.cancelled = true;
      },
    },
    // Nothing is read ahead: each chunk is made only when the route asks for it.
    { highWaterMark: 0 },
  );
  // Node sends a streamed request body only in half-duplex mode.
  return { init: { method: "PUT", headers: { cookie: cookieHeader(session()), ...headers }, body, duplex: "half" }, source };
}

const RESUME_PATH = ["recruiting", "applications", "a1", "resume"];
const RESUME_URL = "http://localhost:3000/api/proxy/recruiting/applications/a1/resume";

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("API_BASE_URL", "http://api.internal:8000");
  vi.stubEnv("SESSION_SECRET", TEST_SESSION_SECRET);
  vi.stubEnv("BFF_SHARED_SECRET", TEST_BFF_SECRET);
  vi.useFakeTimers({ now: NOW, toFake: ["Date"] });
  fetchMock.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("API proxy route: mapping", () => {
  it("forwards a health check to the API root and relays a 503 report untouched", async () => {
    const report = { status: "not_ready", checked_at: "2026-12-10T04:30:00Z", checks: {} };
    fetchMock.mockResolvedValue(Response.json(report, { status: 503, headers: { "set-cookie": "a=b" } }));

    const response = await call(GET, ["health", "ready"], "http://web.test/api/proxy/health/ready", {
      headers: { accept: "application/json", cookie: "theme=dark" },
    });

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://api.internal:8000/health/ready");
    expect(init?.method).toBe("GET");
    expect(init?.redirect).toBe("manual");
    expect(init?.signal).toBeInstanceOf(AbortSignal);
    expect(new Headers(init?.headers).get("cookie")).toBeNull();
    expect(new Headers(init?.headers).get("accept")).toBe("application/json");
    expect(response.status).toBe(503);
    expect(response.headers.get("set-cookie")).toBeNull();
    expect(await response.json()).toEqual(report);
  });

  it("forwards other paths under /api/v1 with the method, body and query string", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));

    await call(POST, ["people"], "http://web.test/api/proxy/people?dry_run=true", {
      method: "POST",
      headers: { "content-type": "application/json", "idempotency-key": "key-1" },
      body: JSON.stringify({ name: "Asha" }),
    });

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://api.internal:8000/api/v1/people?dry_run=true");
    expect(init?.method).toBe("POST");
    expect(new TextDecoder().decode(init?.body as ArrayBuffer)).toBe('{"name":"Asha"}');
    expect(new Headers(init?.headers).get("idempotency-key")).toBe("key-1");
  });

  it("refuses path traversal with a 400 problem and never calls the API", async () => {
    const response = await call(DELETE, ["..", "admin"], "http://web.test/api/proxy/../admin", { method: "DELETE" });

    expect(fetchMock).not.toHaveBeenCalled();
    expect(response.status).toBe(400);
    expect(response.headers.get("content-type")).toBe("application/problem+json");
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.badRequest, status: 400 });
  });

  it("refuses encoded slashes in the raw path", async () => {
    const response = await call(GET, ["a/b"], "http://web.test/api/proxy/a%2Fb");

    expect(fetchMock).not.toHaveBeenCalled();
    expect(response.status).toBe(400);
  });

  it("answers a 502 upstream-unavailable problem when the API cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));

    const response = await call(GET, ["meta"], "http://web.test/api/proxy/meta");

    expect(response.status).toBe(502);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({
      type: PROBLEM_TYPES.upstreamUnavailable,
      title: "API unavailable",
      status: 502,
      detail: "The web app could not reach the Verve API.",
    });
  });
});

describe("API proxy route: the size of a body", () => {
  it("refuses a body whose Content-Length is over 6 MiB with a 413 problem, before reading any of it", async () => {
    const request = new Request(RESUME_URL, {
      method: "PUT",
      headers: { cookie: cookieHeader(session()), "content-length": String(MAX_REQUEST_BODY_BYTES + 1) },
      body: "the start of a large upload",
    });

    const response = await PUT(request, { params: Promise.resolve({ path: RESUME_PATH }) });

    expect(fetchMock).not.toHaveBeenCalled();
    expect(request.bodyUsed).toBe(false);
    expect(response.status).toBe(413);
    expect(response.headers.get("content-type")).toBe("application/problem+json");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.payloadTooLarge, status: 413 });
  });

  it("stops reading a streamed body as soon as it passes 6 MiB, and refuses it with a 413 problem", async () => {
    // Eight chunks of 1 MiB: the seventh takes the body past the limit.
    const { init, source } = streamedUpload(Array<number>(8).fill(MIB));

    const response = await call(PUT, RESUME_PATH, RESUME_URL, init);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(source).toEqual({ read: 7, cancelled: true });
    expect(response.status).toBe(413);
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.payloadTooLarge, status: 413 });
  });

  it("refuses a body longer than its Content-Length says once it passes 6 MiB", async () => {
    const { init, source } = streamedUpload([4 * MIB, 4 * MIB], { "content-length": "1024" });

    const response = await call(PUT, RESUME_PATH, RESUME_URL, init);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(source.cancelled).toBe(true);
    expect(response.status).toBe(413);
  });

  it.each([
    ["just under", MAX_REQUEST_BODY_BYTES - 1],
    ["exactly at", MAX_REQUEST_BODY_BYTES],
  ])("forwards a streamed body %s the limit whole", async (_, size) => {
    fetchMock.mockResolvedValue(Response.json({ status: "pending" }, { status: 202 }));
    // Two chunks, the way a multipart upload arrives.
    const { init } = streamedUpload([MIB, size - MIB]);

    const response = await call(PUT, RESUME_PATH, RESUME_URL, init);

    const [url, sentInit] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://api.internal:8000/api/v1/recruiting/applications/a1/resume");
    const forwarded = new Uint8Array(sentInit?.body as ArrayBuffer);
    expect(forwarded.byteLength).toBe(size);
    expect(forwarded.every((byte) => byte === 0x61)).toBe(true);
    expect(response.status).toBe(202);
  });
});

describe("API proxy route: slow answers and event streams", () => {
  const ASK_URL = "http://localhost:3000/api/proxy/knowledge/ask";

  /** A question as the Ask policies panel sends it. */
  function ask(): Promise<Response> {
    return call(POST, ["knowledge", "ask"], ASK_URL, {
      method: "POST",
      headers: { cookie: cookieHeader(session()), "content-type": "application/json", accept: "text/event-stream" },
      body: JSON.stringify({ question: "Can I carry forward unused sick leave?", history: [] }),
    });
  }

  /** The API answers at once with an event stream the test writes by hand. */
  function streamingApi() {
    const encoder = new TextEncoder();
    const upstream = { cancelled: false };
    let controller: ReadableStreamDefaultController<Uint8Array> | undefined;
    const body = new ReadableStream<Uint8Array>({
      start(started) {
        controller = started;
      },
      cancel() {
        upstream.cancelled = true;
      },
    });
    fetchMock.mockResolvedValue(
      new Response(body, { status: 200, headers: { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store" } }),
    );
    return {
      upstream,
      send: (text: string) => controller?.enqueue(encoder.encode(text)),
      finish: () => controller?.close(),
    };
  }

  beforeEach(() => {
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
  });

  it("still answers 502 when the API has not started answering within 10 seconds", async () => {
    fetchMock.mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
        }),
    );

    const pending = call(GET, ["meta"], "http://localhost:3000/api/proxy/meta");
    await vi.advanceTimersByTimeAsync(UPSTREAM_TIMEOUT_MS);

    const response = await pending;
    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.upstreamUnavailable });
  });

  it("relays a cited answer as it is written, past 10 seconds, with compression kept off", async () => {
    const api = streamingApi();

    const response = await ask();
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/event-stream; charset=utf-8");
    expect(response.headers.get("cache-control")).toBe("no-store, no-transform");
    expect(response.headers.get("x-accel-buffering")).toBe("no");
    const text = response.text();

    api.send("event: retrieval\ndata: {}\n\n");
    await vi.advanceTimersByTimeAsync(15_000);
    api.send(": ping\n\n");
    await vi.advanceTimersByTimeAsync(15_000);
    api.send("event: answer.completed\ndata: {}\n\n");
    api.finish();

    expect(await text).toBe("event: retrieval\ndata: {}\n\n: ping\n\nevent: answer.completed\ndata: {}\n\n");
    expect(api.upstream.cancelled).toBe(false);
  });

  it("ends a stream that goes quiet for 30 seconds: the browser sees it end, and the API's stream is let go", async () => {
    const api = streamingApi();

    const response = await ask();
    const text = response.text();
    api.send("event: retrieval\ndata: {}\n\n");
    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS);

    expect(await text).toBe("event: retrieval\ndata: {}\n\n");
    expect(api.upstream.cancelled).toBe(true);
  });
});

describe("API proxy route: the session", () => {
  it("adds the session's access token as the only credential", async () => {
    fetchMock.mockResolvedValue(Response.json({ items: [], next_cursor: null }));

    await call(GET, ["people"], "http://localhost:3000/api/proxy/people", {
      headers: { cookie: cookieHeader(session()), authorization: "Bearer made-up-by-the-page" },
    });

    const headers = new Headers(fetchMock.mock.calls[0]?.[1]?.headers);
    expect(headers.get("authorization")).toBe("Bearer fake-access-1");
    expect(headers.get("cookie")).toBeNull();
  });

  it("never forwards a browser-sent Authorization header, even without a session", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 401 }));

    await call(GET, ["people"], "http://localhost:3000/api/proxy/people", { headers: { authorization: "Bearer stolen" } });

    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("authorization")).toBeNull();
  });

  it("signs the browser's address for the API", async () => {
    // Two proxies in front: the edge appended the browser's address, then an internal hop its own.
    vi.stubEnv("TRUSTED_PROXY_HOPS", "2");
    fetchMock.mockResolvedValue(Response.json({}));

    await call(GET, ["people"], "http://localhost:3000/api/proxy/people", {
      headers: { cookie: cookieHeader(session()), "x-forwarded-for": "203.0.113.7, 10.0.0.1" },
    });

    const headers = new Headers(fetchMock.mock.calls[0]?.[1]?.headers);
    expect(headers.get("x-verve-client-ip")).toBe("203.0.113.7");
    expect(headers.get("x-verve-client-ip-signature")).toMatch(new RegExp(`^t=${Math.floor(NOW / 1000)},v1=[0-9a-f]{64}$`));
  });

  it("sends no client address when no trusted proxy is configured", async () => {
    fetchMock.mockResolvedValue(Response.json({}));

    await call(GET, ["people"], "http://localhost:3000/api/proxy/people", {
      headers: { cookie: cookieHeader(session()), "x-forwarded-for": "203.0.113.7" },
    });

    const headers = new Headers(fetchMock.mock.calls[0]?.[1]?.headers);
    expect(headers.get("x-verve-client-ip")).toBeNull();
    expect(headers.get("x-verve-client-ip-signature")).toBeNull();
  });

  it("renews an expired access token, retries with the new one and stores the new session", async () => {
    fetchMock.mockImplementation((url) =>
      Promise.resolve(String(url).endsWith("/auth/refresh") ? Response.json(tokenPair("new")) : Response.json({ ok: true })),
    );

    const response = await call(GET, ["people"], "http://localhost:3000/api/proxy/people", {
      headers: { cookie: cookieHeader(expiredAccessSession()) },
    });

    expect(callsTo("/api/v1/auth/refresh")).toHaveLength(1);
    expect(new Headers(callsTo("/api/v1/people")[0]?.[1]?.headers).get("authorization")).toBe("Bearer fake-access-new");
    const setCookie = response.headers.get("set-cookie");
    expect(setCookie).toMatch(/^verve_session=v1\..+; Path=\/; Max-Age=\d+; HttpOnly; SameSite=Lax$/);
    expect(unsealSession(sealedValueOf(setCookie), TEST_SESSION_SECRET)?.refresh.value).toBe("fake-refresh-new");
    // The tokens stay inside the sealed cookie: neither the header nor the body shows them.
    expect(setCookie).not.toContain("fake-");
    expect(await response.text()).not.toContain("fake-");
  });

  it("on a 401 from the API, renews once and retries the same body", async () => {
    let peopleCalls = 0;
    fetchMock.mockImplementation((url) => {
      if (String(url).endsWith("/auth/refresh")) {
        return Promise.resolve(Response.json(tokenPair("new")));
      }
      peopleCalls += 1;
      return Promise.resolve(peopleCalls === 1 ? new Response(null, { status: 401 }) : Response.json({ id: "x" }, { status: 201 }));
    });

    const response = await call(POST, ["people"], "http://localhost:3000/api/proxy/people", {
      method: "POST",
      headers: { cookie: cookieHeader(session()), "content-type": "application/json" },
      body: '{"first_name":"Asha"}',
    });

    const attempts = callsTo("/api/v1/people");
    expect(attempts).toHaveLength(2);
    expect(attempts.map(([, init]) => new Headers(init?.headers).get("authorization"))).toEqual([
      "Bearer fake-access-1",
      "Bearer fake-access-new",
    ]);
    expect(attempts.map(([, init]) => new TextDecoder().decode(init?.body as ArrayBuffer))).toEqual([
      '{"first_name":"Asha"}',
      '{"first_name":"Asha"}',
    ]);
    expect(response.status).toBe(201);
  });

  it("clears the cookie and answers 401 when the renewal is refused", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 401 }));

    const response = await call(GET, ["people"], "http://localhost:3000/api/proxy/people", {
      headers: { cookie: cookieHeader(session()) },
    });

    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.sessionExpired });
    expect(response.headers.get("set-cookie")).toMatch(/^verve_session=; Path=\/; Max-Age=0; HttpOnly; SameSite=Lax$/);
  });

  it("removes a cookie it cannot open and forwards the request anonymously", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 401 }));

    const response = await call(GET, ["people"], "http://localhost:3000/api/proxy/people", {
      headers: { cookie: "verve_session=v1.forged-value" },
    });

    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("authorization")).toBeNull();
    expect(response.headers.get("set-cookie")).toMatch(/^verve_session=; .*Max-Age=0/);
  });

  it("marks the cookie Secure everywhere except plain http on this machine", async () => {
    fetchMock.mockImplementation((url) =>
      Promise.resolve(String(url).endsWith("/auth/refresh") ? Response.json(tokenPair("new")) : Response.json({})),
    );

    const response = await call(GET, ["people"], "https://verve.example.com/api/proxy/people", {
      headers: { cookie: cookieHeader(expiredAccessSession()) },
    });

    expect(response.headers.get("set-cookie")).toMatch(/; HttpOnly; SameSite=Lax; Secure$/);
  });
});
