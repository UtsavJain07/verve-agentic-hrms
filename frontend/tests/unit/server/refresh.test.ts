// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { refreshSession, refreshesInFlight } from "@/lib/server/refresh";
import { sendAsViewer } from "@/lib/server/send-as-viewer";

import { ACCESS_LIFETIME_SECONDS, NOW, REFRESH_LIFETIME_SECONDS, expiredAccessSession, session, tokenPair } from "../../support/session";

const fetchMock = vi.fn<typeof fetch>();
const incoming = new Request("http://localhost:3000/api/proxy/people", { headers: { "x-forwarded-for": "203.0.113.7" } });

/** A fetch answer that settles only when the test says so. */
function deferredAnswer() {
  let resolve: (response: Response) => void = () => {};
  const promise = new Promise<Response>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

function refreshCalls() {
  return fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/api/v1/auth/refresh"));
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("API_BASE_URL", "http://api.internal:8000");
  vi.stubEnv("BFF_SHARED_SECRET", "test-bff-secret");
  vi.stubEnv("TRUSTED_PROXY_HOPS", "1");
  vi.useFakeTimers({ now: NOW, toFake: ["Date"] });
  fetchMock.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("refreshSession", () => {
  it("is single-flight: ten parallel renewals of one token make one API call", async () => {
    const answer = deferredAnswer();
    fetchMock.mockReturnValue(answer.promise);
    const old = expiredAccessSession();

    const renewals = Array.from({ length: 10 }, () => refreshSession(old, incoming));
    expect(refreshesInFlight()).toBe(1);
    answer.resolve(Response.json(tokenPair("new")));
    const outcomes = await Promise.all(renewals);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    for (const outcome of outcomes) {
      expect(outcome).toEqual({ kind: "refreshed", session: expect.objectContaining({ access: expect.objectContaining({ value: "fake-access-new" }) }) });
    }
    // Finished exchanges are forgotten, so a later renewal starts afresh.
    expect(refreshesInFlight()).toBe(0);
  });

  it("sends the refresh token in the body, with the signed client address", async () => {
    fetchMock.mockResolvedValue(Response.json(tokenPair("new")));
    await refreshSession(expiredAccessSession(), incoming);

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://api.internal:8000/api/v1/auth/refresh");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ refresh_token: "fake-refresh-old" });
    const headers = new Headers(init?.headers);
    expect(headers.get("x-verve-client-ip")).toBe("203.0.113.7");
    expect(headers.get("x-verve-client-ip-signature")).toMatch(/^t=\d+,v1=[0-9a-f]{64}$/);
    expect(headers.get("authorization")).toBeNull();
  });

  it("keeps different refresh tokens apart", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(Response.json(tokenPair("new"))));
    await Promise.all([refreshSession(expiredAccessSession("a"), incoming), refreshSession(expiredAccessSession("b"), incoming)]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("times renewed tokens on this server's clock, even from an API frozen weeks earlier", async () => {
    // The API's clock reads 26 October 2026 at 10:00 in India, weeks before NOW.
    fetchMock.mockResolvedValue(Response.json(tokenPair("new", Date.UTC(2026, 9, 26, 4, 30))));

    const outcome = await refreshSession(expiredAccessSession(), incoming);

    expect(outcome).toMatchObject({
      kind: "refreshed",
      session: { access: { expiresAt: NOW + ACCESS_LIFETIME_SECONDS * 1000 }, refresh: { expiresAt: NOW + REFRESH_LIFETIME_SECONDS * 1000 } },
    });
  });

  it("reports a refused token as rejected", async () => {
    fetchMock.mockResolvedValue(Response.json({ type: "urn:verve:problem:invalid-refresh-token" }, { status: 401 }));
    await expect(refreshSession(expiredAccessSession(), incoming)).resolves.toEqual({ kind: "rejected" });
  });

  it("reports server errors, rate limits and network failures as unavailable", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 503 }));
    await expect(refreshSession(expiredAccessSession("1"), incoming)).resolves.toEqual({ kind: "unavailable" });
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 429 }));
    await expect(refreshSession(expiredAccessSession("2"), incoming)).resolves.toEqual({ kind: "unavailable" });
    fetchMock.mockRejectedValueOnce(new TypeError("fetch failed"));
    await expect(refreshSession(expiredAccessSession("3"), incoming)).resolves.toEqual({ kind: "unavailable" });
  });
});

describe("sendAsViewer", () => {
  const ok = () => Promise.resolve(Response.json({ ok: true }));

  it("sends the session's access token", async () => {
    const send = vi.fn(ok);
    const result = await sendAsViewer(session(), send, incoming);
    expect(send).toHaveBeenCalledWith("fake-access-1");
    expect(result.change).toBe("keep");
    expect(result.response.status).toBe(200);
  });

  it("sends no token without a session", async () => {
    const send = vi.fn(ok);
    await sendAsViewer(null, send, incoming);
    expect(send).toHaveBeenCalledWith(null);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("renews an expired access token before sending, and stores the new session", async () => {
    fetchMock.mockResolvedValue(Response.json(tokenPair("new")));
    const send = vi.fn(ok);

    const result = await sendAsViewer(expiredAccessSession(), send, incoming);

    expect(refreshCalls()).toHaveLength(1);
    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith("fake-access-new");
    expect(result.change).toBe("store");
    expect(result.session?.refresh.value).toBe("fake-refresh-new");
  });

  it("on a 401, renews once and retries once", async () => {
    fetchMock.mockResolvedValue(Response.json(tokenPair("new")));
    const send = vi
      .fn<(token: string | null) => Promise<Response>>()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(Response.json({ ok: true }));

    const result = await sendAsViewer(session(), send, incoming);

    expect(send.mock.calls).toEqual([["fake-access-1"], ["fake-access-new"]]);
    expect(refreshCalls()).toHaveLength(1);
    expect(result.response.status).toBe(200);
    expect(result.change).toBe("store");
  });

  it("does not loop: a second 401 after the retry is passed on", async () => {
    fetchMock.mockResolvedValue(Response.json(tokenPair("new")));
    const send = vi.fn(() => Promise.resolve(new Response(null, { status: 401 })));

    const result = await sendAsViewer(session(), send, incoming);

    expect(send).toHaveBeenCalledTimes(2);
    expect(refreshCalls()).toHaveLength(1);
    expect(result.response.status).toBe(401);
  });

  it("ends the session when renewal is refused: a 401 problem and a cleared cookie", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 401 }));
    const send = vi.fn(() => Promise.resolve(new Response(null, { status: 401 })));

    const result = await sendAsViewer(session(), send, incoming);

    expect(result.change).toBe("clear");
    expect(result.session).toBeNull();
    expect(result.response.status).toBe(401);
    expect(await result.response.json()).toMatchObject({ type: "urn:verve:problem:session-expired" });
  });

  it("keeps the cookie when the API cannot be reached for a renewal", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));
    const send = vi.fn(ok);

    const result = await sendAsViewer(expiredAccessSession(), send, incoming);

    expect(send).not.toHaveBeenCalled();
    expect(result.change).toBe("keep");
    expect(result.response.status).toBe(502);
  });

  it("still stores renewed tokens when the request after the renewal fails", async () => {
    fetchMock.mockResolvedValue(Response.json(tokenPair("new")));
    const send = vi.fn(() => Promise.reject(new TypeError("fetch failed")));

    const result = await sendAsViewer(expiredAccessSession(), send, incoming);

    expect(result.response.status).toBe(502);
    expect(result.change).toBe("store");
    expect(result.session?.access.value).toBe("fake-access-new");
  });
});
