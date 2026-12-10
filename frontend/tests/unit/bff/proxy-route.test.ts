// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DELETE, GET, POST } from "@/app/api/proxy/[...path]/route";
import { PROBLEM_TYPES } from "@/lib/bff/problem-types";

const fetchMock = vi.fn<typeof fetch>();

function call(handler: typeof GET, path: string[], url: string, init?: RequestInit) {
  return handler(new Request(url, init), { params: Promise.resolve({ path }) });
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("API_BASE_URL", "http://api.internal:8000");
  fetchMock.mockReset();
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("API proxy route", () => {
  it("forwards a health check to the API root and relays a 503 report untouched", async () => {
    const report = { status: "not_ready", checked_at: "2026-12-10T04:30:00Z", checks: {} };
    fetchMock.mockResolvedValue(Response.json(report, { status: 503, headers: { "set-cookie": "a=b" } }));

    const response = await call(GET, ["health", "ready"], "http://web.test/api/proxy/health/ready", {
      headers: { accept: "application/json", cookie: "session=secret" },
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
