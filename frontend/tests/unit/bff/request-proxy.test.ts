// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import { readCookie, withCookie } from "@/lib/server/request-session";
import { SESSION_COOKIE, unsealSession } from "@/lib/server/session";
import { proxy } from "@/proxy";

import {
  NOW,
  TEST_SESSION_SECRET,
  cookieHeader,
  expiredAccessSession,
  sealedValueOf,
  session,
  tokenPair,
} from "../../support/session";

const SITE = "http://localhost:3000";
const fetchMock = vi.fn<typeof fetch>();

function request(path: string, init: { method?: string; headers?: Record<string, string> } = {}) {
  return new NextRequest(`${SITE}${path}`, init);
}

/** NextResponse.next() marks "carry on to the page or route" with this header. */
function passedThrough(response: Response): boolean {
  return response.headers.get("x-middleware-next") === "1";
}

/** The Cookie header NextResponse.next({ request }) hands to the page render, if it was rewritten. */
function cookieForRender(response: Response): string | null {
  return response.headers.get("x-middleware-request-cookie");
}

beforeEach(() => {
  vi.stubEnv("SESSION_SECRET", TEST_SESSION_SECRET);
  vi.stubGlobal("fetch", fetchMock);
  vi.useFakeTimers({ now: NOW, toFake: ["Date"] });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

describe("request proxy: CSRF on /api", () => {
  it("lets reads through", async () => {
    expect(passedThrough(await proxy(request("/api/proxy/people")))).toBe(true);
  });

  it("lets a same-origin change with the header through", async () => {
    const response = await proxy(
      request("/api/auth/persona", { method: "POST", headers: { "x-verve-csrf": "1", origin: SITE } }),
    );
    expect(passedThrough(response)).toBe(true);
  });

  it("answers 403 problems for changes without the header or from another origin", async () => {
    const refused: Record<string, string>[] = [
      { origin: SITE },
      { "x-verve-csrf": "1", origin: "https://evil.example" },
      { "x-verve-csrf": "1" },
    ];
    for (const headers of refused) {
      const response = await proxy(request("/api/proxy/people", { method: "POST", headers }));
      expect(response.status).toBe(403);
      expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.csrfRejected, status: 403 });
    }
  });

  it("guards the sign-in routes too", async () => {
    expect((await proxy(request("/api/auth/login", { method: "POST", headers: { origin: SITE } }))).status).toBe(403);
    expect((await proxy(request("/api/auth/logout", { method: "POST", headers: { origin: SITE } }))).status).toBe(403);
  });
});

describe("request proxy: /app needs a session", () => {
  it("sends an anonymous visitor to sign in, remembering the page", async () => {
    const response = await proxy(request("/app/people?department=eng"));
    expect(response.status).toBe(307);
    const location = new URL(response.headers.get("location") ?? "");
    expect(location.pathname).toBe("/login");
    expect(location.searchParams.get("next")).toBe("/app/people?department=eng");
    expect(location.searchParams.has("reason")).toBe(false);
  });

  it("lets a signed-in visitor through without calling the API", async () => {
    const response = await proxy(request("/app/org", { headers: { cookie: cookieHeader(session()) } }));
    expect(passedThrough(response)).toBe(true);
    expect(cookieForRender(response)).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("treats a forged cookie as an ended session: clears it and says why", async () => {
    const response = await proxy(request("/app", { headers: { cookie: "verve_session=v1.forged" } }));
    expect(response.status).toBe(307);
    expect(new URL(response.headers.get("location") ?? "").searchParams.get("reason")).toBe("expired");
    expect(response.headers.get("set-cookie")).toMatch(/^verve_session=; .*Max-Age=0/);
  });

  it("treats every session as missing when the server has no usable secret", async () => {
    vi.stubEnv("SESSION_SECRET", "short");
    expect((await proxy(request("/app", { headers: { cookie: cookieHeader(session()) } }))).status).toBe(307);
  });
});

describe("request proxy: renewing a page's session before it renders", () => {
  it("renews an expiring session, stores it, and hands the new cookie to the render", async () => {
    fetchMock.mockResolvedValue(Response.json(tokenPair("renewed")));
    const response = await proxy(request("/app/people", { headers: { cookie: cookieHeader(expiredAccessSession()) } }));

    expect(passedThrough(response)).toBe(true);
    const stored = unsealSession(sealedValueOf(response.headers.get("set-cookie")), TEST_SESSION_SECRET);
    expect(stored?.access.value).toBe("fake-access-renewed");

    // The render sees the same renewed session, and the other cookies are untouched.
    const forwarded = cookieForRender(response) ?? "";
    expect(readCookie(new Headers({ cookie: forwarded }), "theme")).toBe("dark");
    const rendered = unsealSession(readCookie(new Headers({ cookie: forwarded }), SESSION_COOKIE), TEST_SESSION_SECRET);
    expect(rendered?.access.value).toBe("fake-access-renewed");
  });

  it("sends the visitor to sign in when the API refuses the refresh token", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 401 }));
    const response = await proxy(request("/app", { headers: { cookie: cookieHeader(expiredAccessSession()) } }));
    expect(response.status).toBe(307);
    expect(new URL(response.headers.get("location") ?? "").searchParams.get("reason")).toBe("expired");
    expect(response.headers.get("set-cookie")).toMatch(/^verve_session=; .*Max-Age=0/);
  });

  it("keeps the session and renders anyway when the API is unreachable", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));
    const response = await proxy(request("/app", { headers: { cookie: cookieHeader(expiredAccessSession()) } }));
    expect(passedThrough(response)).toBe(true);
    expect(response.headers.get("set-cookie")).toBeNull();
  });
});

describe("withCookie", () => {
  it("replaces the named cookie and keeps the rest", () => {
    expect(withCookie("a=1; verve_session=old; b=2", "verve_session", "new")).toBe("a=1; b=2; verve_session=new");
  });

  it("adds the cookie when it is missing, or when there is no header", () => {
    expect(withCookie("a=1", "verve_session", "new")).toBe("a=1; verve_session=new");
    expect(withCookie(null, "verve_session", "new")).toBe("verve_session=new");
  });

  it("does not mistake a cookie whose name merely contains the name", () => {
    expect(withCookie("my_verve_session=x", "verve_session", "new")).toBe("my_verve_session=x; verve_session=new");
  });
});
