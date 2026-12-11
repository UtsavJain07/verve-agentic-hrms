// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PROBLEM_TYPES } from "@/lib/bff/problem-types";
import { STREAM_CONNECT_TIMEOUT_MS, relayNotificationStream } from "@/lib/server/stream";
import { unsealSession } from "@/lib/server/session";

import { NOW, TEST_BFF_SECRET, TEST_SESSION_SECRET, cookieHeader, expiredAccessSession, sealedValueOf, session, tokenPair } from "../../support/session";

const fetchMock = vi.fn<typeof fetch>();

/** An event stream as the API sends it. */
function apiStream(text: string): Response {
  return new Response(new TextEncoder().encode(text), { status: 200, headers: { "content-type": "text/event-stream" } });
}

/** A fetch that never answers until its signal aborts, like an API that hangs. */
function hangingFetch(_url: string | URL | Request, init?: RequestInit): Promise<Response> {
  return new Promise((_resolve, reject) => {
    init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
  });
}

function streamRequest(headers: Record<string, string> = {}, signal?: AbortSignal): Request {
  return new Request("http://localhost:3000/api/stream", { headers, signal });
}

/** The calls made to a given API path, in order. */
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

describe("the notification stream route", () => {
  it("answers 401 without a session and never calls the API", async () => {
    const response = await relayNotificationStream(streamRequest());

    expect(fetchMock).not.toHaveBeenCalled();
    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.sessionExpired });
  });

  it("opens the API's stream with the session's token and relays it untouched", async () => {
    fetchMock.mockResolvedValue(apiStream(": connected\nretry: 3000\n\n: ping\n\n"));

    const response = await relayNotificationStream(
      streamRequest({ cookie: cookieHeader(session()), "last-event-id": "41", authorization: "Bearer made-up" }),
    );

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://api.internal:8000/api/v1/stream");
    const sent = new Headers(init?.headers);
    expect(sent.get("authorization")).toBe("Bearer fake-access-1");
    expect(sent.get("accept")).toBe("text/event-stream");
    expect(sent.get("last-event-id")).toBe("41");
    expect(sent.get("cookie")).toBeNull();
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/event-stream; charset=utf-8");
    // no-transform keeps compression (and its buffering) off the stream.
    expect(response.headers.get("cache-control")).toBe("no-store, no-transform");
    expect(response.headers.get("x-accel-buffering")).toBe("no");
    expect(await response.text()).toBe(": connected\nretry: 3000\n\n: ping\n\n");
  });

  it("renews an expired access token first, and stores the renewed session", async () => {
    fetchMock.mockImplementation((url) =>
      Promise.resolve(String(url).endsWith("/auth/refresh") ? Response.json(tokenPair("new")) : apiStream(": connected\n\n")),
    );

    const response = await relayNotificationStream(streamRequest({ cookie: cookieHeader(expiredAccessSession()) }));

    expect(callsTo("/api/v1/auth/refresh")).toHaveLength(1);
    expect(new Headers(callsTo("/api/v1/stream")[0]?.[1]?.headers).get("authorization")).toBe("Bearer fake-access-new");
    expect(response.status).toBe(200);
    expect(unsealSession(sealedValueOf(response.headers.get("set-cookie")), TEST_SESSION_SECRET)?.refresh.value).toBe("fake-refresh-new");
  });

  it("relays the API's problem when it refuses the stream", async () => {
    const problem = { type: "urn:verve:problem:not-ready", title: "Not ready", status: 503 };
    fetchMock.mockResolvedValue(Response.json(problem, { status: 503, headers: { "content-type": "application/problem+json" } }));

    const response = await relayNotificationStream(streamRequest({ cookie: cookieHeader(session()) }));

    expect(response.status).toBe(503);
    expect(await response.json()).toEqual(problem);
  });

  it("answers 502 when the API cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));

    const response = await relayNotificationStream(streamRequest({ cookie: cookieHeader(session()) }));

    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({ type: PROBLEM_TYPES.upstreamUnavailable });
  });

  it("gives up when the API takes too long to start answering", async () => {
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
    fetchMock.mockImplementation(hangingFetch);

    const pending = relayNotificationStream(streamRequest({ cookie: cookieHeader(session()) }));
    await vi.advanceTimersByTimeAsync(STREAM_CONNECT_TIMEOUT_MS);
    const response = await pending;

    expect(response.status).toBe(502);
  });

  it("closes the API's stream when the browser goes away", async () => {
    let upstreamSignal: AbortSignal | undefined;
    fetchMock.mockImplementation((_url, init) => {
      upstreamSignal = init?.signal ?? undefined;
      return Promise.resolve(apiStream(": connected\n\n"));
    });
    const browser = new AbortController();

    await relayNotificationStream(streamRequest({ cookie: cookieHeader(session()) }, browser.signal));
    expect(upstreamSignal?.aborted).toBe(false);
    browser.abort();

    expect(upstreamSignal?.aborted).toBe(true);
  });
});
