// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DELETE, GET, POST } from "@/app/api/proxy/[...path]/route";
import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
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
