// @vitest-environment node
import type * as NextServer from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { POST as login } from "@/app/api/auth/login/route";
import { POST as logout } from "@/app/api/auth/logout/route";
import { POST as persona } from "@/app/api/auth/persona/route";
import { GET as getSession } from "@/app/api/auth/session/route";
import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import { unsealSession } from "@/lib/server/session";

import { ME, NOW, TEST_BFF_SECRET, TEST_SESSION_SECRET, cookieHeader, sealedValueOf, session, tokenPair } from "../../support/session";

// Outside a Next.js request there is no connection to wait for.
vi.mock("next/server", async (importOriginal) => ({
  ...(await importOriginal<typeof NextServer>()),
  connection: () => Promise.resolve(),
}));

const fetchMock = vi.fn<typeof fetch>();
const SITE = "http://localhost:3000";

function post(path: string, body: unknown, headers: Record<string, string> = {}): Request {
  return new Request(`${SITE}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-verve-csrf": "1", origin: SITE, ...headers },
    body: JSON.stringify(body),
  });
}

/** The API answers: a token pair for sign-ins and refreshes, Me for /auth/me, 204 for logout. */
function apiAnswers(overrides: Record<string, () => Response> = {}) {
  fetchMock.mockImplementation((url) => {
    const path = new URL(String(url)).pathname.replace("/api/v1", "");
    const answer =
      overrides[path] ??
      {
        "/auth/login": () => Response.json(tokenPair("new")),
        "/auth/persona": () => Response.json(tokenPair("new")),
        "/auth/refresh": () => Response.json(tokenPair("renewed")),
        "/auth/logout": () => new Response(null, { status: 204 }),
        "/auth/me": () => Response.json(ME),
      }[path];
    return Promise.resolve(answer ? answer() : new Response(null, { status: 404 }));
  });
}

function apiCalls(path: string) {
  return fetchMock.mock.calls.filter(([url]) => new URL(String(url)).pathname === `/api/v1${path}`);
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("API_BASE_URL", "http://api.internal:8000");
  vi.stubEnv("SESSION_SECRET", TEST_SESSION_SECRET);
  vi.stubEnv("BFF_SHARED_SECRET", TEST_BFF_SECRET);
  vi.useFakeTimers({ now: NOW, toFake: ["Date"] });
  vi.spyOn(console, "error").mockImplementation(() => {});
  fetchMock.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("POST /api/auth/login", () => {
  it("signs in, seals both tokens into an httpOnly cookie and answers with Me only", async () => {
    apiAnswers();

    const response = await login(post("/api/auth/login", { email: "priya.nair@example.com", password: "a-fake-password" }));

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(ME);
    const setCookie = response.headers.get("set-cookie") ?? "";
    expect(setCookie).toMatch(/^verve_session=v1\.[\w-]+; Path=\/; Max-Age=604800; HttpOnly; SameSite=Lax$/);
    expect(setCookie).not.toContain("fake-");
    const stored = unsealSession(sealedValueOf(setCookie), TEST_SESSION_SECRET);
    expect(stored?.access.value).toBe("fake-access-new");
    expect(stored?.refresh.value).toBe("fake-refresh-new");
    expect(JSON.parse(String(apiCalls("/auth/login")[0]?.[1]?.body))).toEqual({
      email: "priya.nair@example.com",
      password: "a-fake-password",
    });
  });

  it("passes the API's problem through, with Retry-After, and sets no cookie", async () => {
    apiAnswers({
      "/auth/login": () =>
        Response.json(
          { type: "urn:verve:problem:rate-limited", title: "Too many attempts", status: 429 },
          { status: 429, headers: { "retry-after": "60", "content-type": "application/problem+json" } },
        ),
    });

    const response = await login(post("/api/auth/login", { email: "priya.nair@example.com", password: "wrong" }));

    expect(response.status).toBe(429);
    expect(response.headers.get("retry-after")).toBe("60");
    expect(response.headers.get("set-cookie")).toBeNull();
  });

  it("refuses a malformed body without calling the API", async () => {
    const response = await login(post("/api/auth/login", { email: "" }));

    expect(response.status).toBe(422);
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.validationFailed });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([undefined, "too-short-secret"])("refuses to work without a usable SESSION_SECRET (%s)", async (secret) => {
    vi.stubEnv("SESSION_SECRET", secret);

    const response = await login(post("/api/auth/login", { email: "priya.nair@example.com", password: "x" }));

    expect(response.status).toBe(500);
    // No detail: visitors learn nothing about how the server is set up.
    expect(await response.json()).toEqual({ type: PROBLEM_TYPES.internalError, title: "Internal server error", status: 500 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("ends the browser's earlier session when someone signs in again", async () => {
    apiAnswers();

    await login(post("/api/auth/login", { email: "priya.nair@example.com", password: "x" }, { cookie: cookieHeader(session("old")) }));

    expect(JSON.parse(String(apiCalls("/auth/logout")[0]?.[1]?.body))).toEqual({ refresh_token: "fake-refresh-old" });
  });

  it("answers 502 when the API cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));

    const response = await login(post("/api/auth/login", { email: "priya.nair@example.com", password: "x" }));

    expect(response.status).toBe(502);
  });
});

describe("POST /api/auth/persona", () => {
  it("signs in as a demo person", async () => {
    apiAnswers();

    vi.stubEnv("TRUSTED_PROXY_HOPS", "1");
    const response = await persona(post("/api/auth/persona", { persona: "meera" }, { "x-forwarded-for": "203.0.113.7" }));

    expect(response.status).toBe(200);
    expect(response.headers.get("set-cookie")).toMatch(/^verve_session=v1\./);
    const [, init] = apiCalls("/auth/persona")[0] ?? [];
    expect(JSON.parse(String(init?.body))).toEqual({ persona: "meera" });
    expect(new Headers(init?.headers).get("x-verve-client-ip")).toBe("203.0.113.7");
  });

  it("refuses an unknown persona", async () => {
    const response = await persona(post("/api/auth/persona", { persona: "mallory" }));
    expect(response.status).toBe(422);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("POST /api/auth/logout", () => {
  it("revokes the refresh token at the API and clears the cookie", async () => {
    apiAnswers();

    const response = await logout(post("/api/auth/logout", {}, { cookie: cookieHeader(session()) }));

    expect(response.status).toBe(204);
    expect(JSON.parse(String(apiCalls("/auth/logout")[0]?.[1]?.body))).toEqual({ refresh_token: "fake-refresh-1" });
    expect(response.headers.get("set-cookie")).toMatch(/^verve_session=; Path=\/; Max-Age=0; HttpOnly; SameSite=Lax$/);
  });

  it("still clears the cookie when the API is down, or when there is no session", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));
    expect((await logout(post("/api/auth/logout", {}, { cookie: cookieHeader(session()) }))).status).toBe(204);
    const anonymous = await logout(post("/api/auth/logout", {}));
    expect(anonymous.status).toBe(204);
    expect(anonymous.headers.get("set-cookie")).toMatch(/Max-Age=0/);
  });
});

describe("GET /api/auth/session", () => {
  function sessionRequest(headers: Record<string, string> = {}) {
    return new Request(`${SITE}/api/auth/session`, { headers });
  }

  it("answers Me for a signed-in browser, without tokens", async () => {
    apiAnswers();

    const response = await getSession(sessionRequest({ cookie: cookieHeader(session()) }));

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(ME);
    expect(new Headers(apiCalls("/auth/me")[0]?.[1]?.headers).get("authorization")).toBe("Bearer fake-access-1");
    // Nothing changed, so the cookie is left alone.
    expect(response.headers.get("set-cookie")).toBeNull();
  });

  it("answers 401 without a session, and never calls the API", async () => {
    const response = await getSession(sessionRequest());

    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.sessionExpired });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("updates the cookie's viewer when the API reports a new role", async () => {
    apiAnswers({ "/auth/me": () => Response.json({ ...ME, role: "manager", permissions: ["directory.read", "leave.approve"] }) });

    const response = await getSession(sessionRequest({ cookie: cookieHeader(session()) }));

    const stored = unsealSession(sealedValueOf(response.headers.get("set-cookie")), TEST_SESSION_SECRET);
    expect(stored?.viewer.role).toBe("manager");
  });

  it("clears the cookie when the session cannot be renewed", async () => {
    apiAnswers({ "/auth/me": () => new Response(null, { status: 401 }), "/auth/refresh": () => new Response(null, { status: 401 }) });

    const response = await getSession(sessionRequest({ cookie: cookieHeader(session()) }));

    expect(response.status).toBe(401);
    expect(response.headers.get("set-cookie")).toMatch(/^verve_session=; .*Max-Age=0/);
  });
});
