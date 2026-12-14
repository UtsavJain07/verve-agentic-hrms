// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  FORWARDED_REQUEST_HEADERS,
  STREAM_IDLE_TIMEOUT_MS,
  UPSTREAM_TIMEOUT_MS,
  buildUpstreamUrl,
  endWhenIdle,
  fetchUpstream,
  filterResponseHeaders,
  forwardRequestHeaders,
  isEventStream,
  isSafeRawPath,
  isSafeSegment,
  problemResponse,
  readBodyWithinLimit,
  relayResponse,
  resolveApiBaseUrl,
} from "@/lib/bff/proxy";

const BASE = "http://api.internal:8000";

/**
 * A response body the test writes by hand, chunk by chunk. `state.cancelled`
 * says whether the reader let it go.
 */
function upstreamBody() {
  const encoder = new TextEncoder();
  const state = { cancelled: false };
  let controller: ReadableStreamDefaultController<Uint8Array> | undefined;
  const body = new ReadableStream<Uint8Array>({
    start(started) {
      controller = started;
    },
    cancel() {
      state.cancelled = true;
    },
  });
  return {
    body,
    state,
    send: (text: string) => controller?.enqueue(encoder.encode(text)),
    finish: () => controller?.close(),
    fail: (error: unknown) => controller?.error(error),
  };
}

/** Everything `stream` sends, as text, once it ends; rejects with the stream's own error. */
async function readText(stream: ReadableStream<Uint8Array>): Promise<string> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      return text + decoder.decode();
    }
    text += decoder.decode(value, { stream: true });
  }
}

describe("resolveApiBaseUrl", () => {
  it("defaults to the local API", () => {
    expect(resolveApiBaseUrl({})).toBe("http://localhost:8000");
  });

  it("reads API_BASE_URL and drops trailing slashes", () => {
    expect(resolveApiBaseUrl({ API_BASE_URL: "http://api:8000//" })).toBe("http://api:8000");
  });
});

describe("buildUpstreamUrl", () => {
  it("maps the health checks onto the API root", () => {
    expect(buildUpstreamUrl(BASE, ["health", "live"], "")).toBe(`${BASE}/health/live`);
    expect(buildUpstreamUrl(BASE, ["health", "ready"], "")).toBe(`${BASE}/health/ready`);
  });

  it("maps everything else under /api/v1 and keeps the query string", () => {
    expect(buildUpstreamUrl(BASE, ["meta"], "")).toBe(`${BASE}/api/v1/meta`);
    expect(buildUpstreamUrl(BASE, ["people", "42"], "?page=2&sort=name")).toBe(
      `${BASE}/api/v1/people/42?page=2&sort=name`,
    );
  });

  it("does not treat other health paths as health checks", () => {
    expect(buildUpstreamUrl(BASE, ["health"], "")).toBe(`${BASE}/api/v1/health`);
    expect(buildUpstreamUrl(BASE, ["health", "live", "extra"], "")).toBe(`${BASE}/api/v1/health/live/extra`);
  });

  it("re-encodes decoded segments", () => {
    expect(buildUpstreamUrl(BASE, ["search", "a b?c#d"], "")).toBe(`${BASE}/api/v1/search/a%20b%3Fc%23d`);
  });

  it.each([[[]], [[".."]], [["meta", ".."]], [["."]], [["a/b"]], [["a\\b"]], [["%2e%2e"]], [["a\u0000"]], [[""]]])(
    "refuses unsafe segments %j",
    (segments) => {
      expect(buildUpstreamUrl(BASE, segments, "")).toBeNull();
    },
  );
});

describe("path safety", () => {
  it.each(["/api/proxy/a%2Fb", "/api/proxy/a%2fb", "/api/proxy/a%5Cb", "/api/proxy/%252e%252e"])(
    "refuses encoded separators in %s",
    (path) => {
      expect(isSafeRawPath(path)).toBe(false);
    },
  );

  it("accepts ordinary paths and encodings", () => {
    expect(isSafeRawPath("/api/proxy/people/42")).toBe(true);
    expect(isSafeRawPath("/api/proxy/search/a%20b")).toBe(true);
  });

  it("accepts ordinary segments", () => {
    expect(isSafeSegment("meta")).toBe(true);
    expect(isSafeSegment("0193a7c2-7d8e-7cc0-8a52-2d6f0a1b3c4d")).toBe(true);
    expect(isSafeSegment("...")).toBe(true);
  });
});

describe("forwardRequestHeaders", () => {
  it("forwards only the allowlisted headers", () => {
    const incoming = new Headers({
      accept: "application/json",
      "content-type": "application/json",
      "if-match": '"3"',
      "idempotency-key": "key-1",
      "last-event-id": "7",
      "x-request-id": "req-1",
      cookie: "session=secret",
      authorization: "Bearer secret",
      host: "web.example",
      connection: "keep-alive",
      "x-forwarded-for": "203.0.113.9",
    });
    const outgoing = forwardRequestHeaders(incoming);
    expect([...outgoing.keys()].sort()).toEqual([...FORWARDED_REQUEST_HEADERS].sort());
    expect(outgoing.get("cookie")).toBeNull();
    expect(outgoing.get("authorization")).toBeNull();
  });
});

describe("readBodyWithinLimit", () => {
  /** A request whose body streams in as `chunks`. */
  function upload(chunks: readonly string[], headers: Record<string, string> = {}): Request {
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) {
          controller.enqueue(encoder.encode(chunk));
        }
        controller.close();
      },
    });
    const init: RequestInit & { duplex: "half" } = { method: "POST", headers, body, duplex: "half" };
    return new Request("http://web.test/api/proxy/people", init);
  }

  it("reads a body within the limit whole, its chunks in order", async () => {
    const body = await readBodyWithinLimit(upload(["ab", "cd", "e"]), 5);
    expect(new TextDecoder().decode(body ?? undefined)).toBe("abcde");
  });

  it("answers null past the limit, by the declared length or by counting", async () => {
    expect(await readBodyWithinLimit(upload(["ab"], { "content-length": "6" }), 5)).toBeNull();
    expect(await readBodyWithinLimit(upload(["abc", "def"]), 5)).toBeNull();
  });

  it("counts the bytes when the declared length is not a number", async () => {
    expect((await readBodyWithinLimit(upload(["abc"], { "content-length": "plenty" }), 5))?.byteLength).toBe(3);
  });

  it("gives an empty body to a request that has none", async () => {
    const body = await readBodyWithinLimit(new Request("http://web.test/api/proxy/people/42", { method: "DELETE" }), 5);
    expect(body?.byteLength).toBe(0);
  });
});

describe("filterResponseHeaders", () => {
  it("drops hop-by-hop headers, cookies, stale encoding headers and headers named by Connection", () => {
    const upstream = new Headers({
      "content-type": "application/json",
      "cache-control": "no-store",
      "x-request-id": "req-1",
      connection: "keep-alive, x-internal-hop",
      "keep-alive": "timeout=5",
      "transfer-encoding": "chunked",
      "set-cookie": "a=b",
      "content-encoding": "gzip",
      "content-length": "120",
      "x-internal-hop": "1",
    });
    const kept = filterResponseHeaders(upstream);
    expect([...kept.keys()].sort()).toEqual(["cache-control", "content-type", "x-request-id"]);
  });
});

describe("isEventStream", () => {
  it.each(["text/event-stream", "text/event-stream; charset=utf-8", "Text/Event-Stream", " text/event-stream ;charset=utf-8"])(
    "recognises %j",
    (contentType) => {
      expect(isEventStream(new Headers({ "content-type": contentType }))).toBe(true);
    },
  );

  it.each(["application/json", "application/problem+json", "text/event-streams", "text/plain; text/event-stream"])("does not take %j for one", (contentType) => {
    expect(isEventStream(new Headers({ "content-type": contentType }))).toBe(false);
  });

  it("does not take an answer without a type for one", () => {
    expect(isEventStream(new Headers())).toBe(false);
  });
});

describe("relayResponse", () => {
  it("passes the status, filtered headers and body through", async () => {
    const upstream = new Response(JSON.stringify({ status: "not_ready" }), {
      status: 503,
      headers: { "content-type": "application/json", "set-cookie": "a=b" },
    });
    const relayed = relayResponse(upstream);
    expect(relayed.status).toBe(503);
    expect(relayed.headers.get("set-cookie")).toBeNull();
    expect(await relayed.json()).toEqual({ status: "not_ready" });
  });

  it("sends no body for statuses that must not have one", async () => {
    const relayed = relayResponse(new Response(null, { status: 204 }));
    expect(relayed.status).toBe(204);
    expect(await relayed.text()).toBe("");
  });

  it("keeps compression and proxy buffers away from an event stream", async () => {
    const upstream = new Response("event: retrieval\ndata: {}\n\n", {
      headers: { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store" },
    });
    const relayed = relayResponse(upstream);
    expect(relayed.headers.get("content-type")).toBe("text/event-stream; charset=utf-8");
    expect(relayed.headers.get("cache-control")).toBe("no-store, no-transform");
    expect(relayed.headers.get("x-accel-buffering")).toBe("no");
    expect(await relayed.text()).toBe("event: retrieval\ndata: {}\n\n");
  });

  it("leaves the caching headers of other answers as the API set them", () => {
    const relayed = relayResponse(Response.json({}, { headers: { "cache-control": "private, max-age=60" } }));
    expect(relayed.headers.get("cache-control")).toBe("private, max-age=60");
    expect(relayed.headers.get("x-accel-buffering")).toBeNull();
  });
});

describe("endWhenIdle", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("passes every chunk on in order, ends with the upstream and leaves no timer behind", async () => {
    const upstream = upstreamBody();
    const text = readText(endWhenIdle(upstream.body, 30_000));

    upstream.send("event: retrieval\n\n");
    upstream.send("event: answer.completed\n\n");
    upstream.finish();

    expect(await text).toBe("event: retrieval\n\nevent: answer.completed\n\n");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps a stream open for as long as it keeps sending, however long that is", async () => {
    const upstream = upstreamBody();
    const text = readText(endWhenIdle(upstream.body, 30_000));

    // Two minutes in all, but never 30 seconds without a chunk.
    for (let minute = 0; minute < 4; minute += 1) {
      upstream.send(": ping\n\n");
      await vi.advanceTimersByTimeAsync(29_999);
    }
    upstream.send("event: answer.completed\n\n");
    upstream.finish();

    expect(await text).toBe(`${": ping\n\n".repeat(4)}event: answer.completed\n\n`);
    expect(upstream.state.cancelled).toBe(false);
  });

  it("ends a stream that goes quiet as a normal end, and lets the upstream go", async () => {
    const upstream = upstreamBody();
    const text = readText(endWhenIdle(upstream.body, 30_000));
    upstream.send("event: retrieval\n\n");

    await vi.advanceTimersByTimeAsync(29_999);
    expect(upstream.state.cancelled).toBe(false);
    await vi.advanceTimersByTimeAsync(1);

    // The reader gets what came before the silence, and then the end, not an error.
    expect(await text).toBe("event: retrieval\n\n");
    expect(upstream.state.cancelled).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("ends a stream that never sends anything", async () => {
    const upstream = upstreamBody();
    const text = readText(endWhenIdle(upstream.body));

    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS);

    expect(await text).toBe("");
    expect(upstream.state.cancelled).toBe(true);
  });

  it("lets the upstream go, and stops its timer, when the reader goes away", async () => {
    const upstream = upstreamBody();
    const stream = endWhenIdle(upstream.body, 30_000);

    await stream.cancel("The browser went away.");

    expect(upstream.state.cancelled).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("passes on an upstream that breaks off", async () => {
    const upstream = upstreamBody();
    const text = readText(endWhenIdle(upstream.body, 30_000));
    upstream.send("event: retrieval\n\n");

    upstream.fail(new TypeError("terminated"));

    await expect(text).rejects.toThrow("terminated");
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("fetchUpstream", () => {
  const URL = `${BASE}/api/v1/knowledge/ask`;
  const fetchMock = vi.fn<typeof fetch>();

  /**
   * Has the fake API answer at once with `contentType` and a body the test
   * writes; like a real fetch, an abort breaks the body off. `signal()` is
   * the signal the call was made with.
   */
  function apiAnswering(contentType: string) {
    const upstream = upstreamBody();
    let signal: AbortSignal | undefined;
    fetchMock.mockImplementation((_url, init) => {
      signal = init?.signal ?? undefined;
      signal?.addEventListener("abort", () => upstream.fail(signal?.reason));
      return Promise.resolve(new Response(upstream.body, { headers: { "content-type": contentType } }));
    });
    return { upstream, signal: () => signal };
  }

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fetchMock.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("passes the request on, with a signal of its own", async () => {
    const api = apiAnswering("application/json");

    await fetchUpstream(URL, { method: "POST", body: "{}", redirect: "manual" }, new AbortController().signal);

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(URL);
    expect(init).toMatchObject({ method: "POST", body: "{}", redirect: "manual" });
    expect(api.signal()).toBeInstanceOf(AbortSignal);
  });

  it("gives up on an answer that has not started within 10 seconds", async () => {
    fetchMock.mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
        }),
    );

    const failed = expect(fetchUpstream(URL, {}, new AbortController().signal)).rejects.toMatchObject({ name: "TimeoutError" });
    await vi.advanceTimersByTimeAsync(UPSTREAM_TIMEOUT_MS);

    await failed;
    expect(vi.getTimerCount()).toBe(0);
  });

  it("holds any other answer to the 10 seconds, body included", async () => {
    const api = apiAnswering("application/json");
    const response = await fetchUpstream(URL, {}, new AbortController().signal);
    api.upstream.send('{"items": [');
    const body = expect(response.text()).rejects.toMatchObject({ name: "TimeoutError" });

    await vi.advanceTimersByTimeAsync(UPSTREAM_TIMEOUT_MS - 1);
    expect(api.signal()?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);

    expect(api.signal()?.aborted).toBe(true);
    await body;
  });

  it("frees an event stream from the 10 seconds once it starts, for as long as it keeps sending", async () => {
    const api = apiAnswering("text/event-stream; charset=utf-8");
    const response = await fetchUpstream(URL, {}, new AbortController().signal);
    const text = readText(response.body!);

    // A minute of answer: a sentence or a ping every 20 seconds.
    for (let sentence = 0; sentence < 3; sentence += 1) {
      api.upstream.send(`event: answer.delta\ndata: {"index": ${sentence}}\n\n`);
      await vi.advanceTimersByTimeAsync(20_000);
    }
    expect(api.signal()?.aborted).toBe(false);
    api.upstream.send("event: answer.completed\n\n");
    api.upstream.finish();

    expect(await text).toContain("event: answer.completed");
    expect(response.headers.get("content-type")).toBe("text/event-stream; charset=utf-8");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("cuts an event stream after 30 seconds of quiet, and the reader sees it end", async () => {
    const api = apiAnswering("text/event-stream");
    const response = await fetchUpstream(URL, {}, new AbortController().signal);
    const text = readText(response.body!);
    api.upstream.send("event: retrieval\n\n");

    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS);

    expect(await text).toBe("event: retrieval\n\n");
    expect(api.upstream.state.cancelled).toBe(true);
  });

  it("gives up on an event stream when the caller goes away", async () => {
    const api = apiAnswering("text/event-stream");
    const browser = new AbortController();
    const response = await fetchUpstream(URL, {}, browser.signal);
    const text = readText(response.body!);

    browser.abort(new DOMException("The browser went away.", "AbortError"));

    expect(api.signal()?.aborted).toBe(true);
    await expect(text).rejects.toMatchObject({ name: "AbortError" });
    expect(vi.getTimerCount()).toBe(0);
  });

  it("leaves no deadline behind when the API cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));

    await expect(fetchUpstream(URL, {}, new AbortController().signal)).rejects.toThrow("fetch failed");

    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("problemResponse", () => {
  it("answers with problem+json that is never cached", async () => {
    const response = problemResponse({ type: "urn:verve:problem:test", title: "Test", status: 418 });
    expect(response.status).toBe(418);
    expect(response.headers.get("content-type")).toBe("application/problem+json");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({ type: "urn:verve:problem:test", title: "Test", status: 418 });
  });
});
