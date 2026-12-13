// @vitest-environment node
import { describe, expect, it } from "vitest";

import {
  FORWARDED_REQUEST_HEADERS,
  buildUpstreamUrl,
  filterResponseHeaders,
  forwardRequestHeaders,
  isSafeRawPath,
  isSafeSegment,
  problemResponse,
  readBodyWithinLimit,
  relayResponse,
  resolveApiBaseUrl,
} from "@/lib/bff/proxy";

const BASE = "http://api.internal:8000";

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
