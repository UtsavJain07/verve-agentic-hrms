// @vitest-environment node
import type * as NextServer from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { publicApi } from "@/lib/server/public-api";

import { TEST_BFF_SECRET } from "../../support/session";

const next = vi.hoisted(() => ({ connection: vi.fn<() => Promise<void>>() }));
// What a page could read about its visitor. A public client must never touch either.
const visitor = vi.hoisted(() => ({ cookies: vi.fn(), headers: vi.fn() }));

vi.mock("next/server", async (importOriginal) => ({
  ...(await importOriginal<typeof NextServer>()),
  connection: next.connection,
}));
vi.mock("next/headers", () => visitor);

const fetchMock = vi.fn<typeof fetch>();

/** The request publicApi() sent to the API, and the options it went with. */
function sent(): { request: Request; init: RequestInit | undefined } {
  const [request, init] = fetchMock.mock.calls[0] ?? [];
  return { request: request as Request, init };
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("API_BASE_URL", "http://api.internal:8000");
  // Set up as for signed-in pages, where calls carry the visitor's signed address.
  vi.stubEnv("BFF_SHARED_SECRET", TEST_BFF_SECRET);
  vi.stubEnv("TRUSTED_PROXY_HOPS", "1");
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(Response.json({ version: "0.10.0" }));
  next.connection.mockReset();
  next.connection.mockResolvedValue(undefined);
  visitor.cookies.mockReset();
  visitor.headers.mockReset();
});

describe("publicApi", () => {
  it("waits for a real request before anything calls the API", async () => {
    const api = await publicApi();
    expect(next.connection).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();

    await api.GET("/meta");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("calls the API anonymously: no cookie, no session token and no visitor address", async () => {
    const api = await publicApi();
    await api.GET("/meta");

    const { request } = sent();
    expect(request.url).toBe("http://api.internal:8000/api/v1/meta");
    expect(request.headers.get("accept")).toBe("application/json");
    expect(request.headers.get("cookie")).toBeNull();
    expect(request.headers.get("authorization")).toBeNull();
    expect(request.headers.get("x-verve-client-ip")).toBeNull();
    expect(request.headers.get("x-verve-client-ip-signature")).toBeNull();
    expect(visitor.cookies).not.toHaveBeenCalled();
    expect(visitor.headers).not.toHaveBeenCalled();
  });

  it("never caches an answer, and gives up when the API is too slow", async () => {
    const api = await publicApi();
    await api.GET("/meta");

    const { request, init } = sent();
    expect(request.cache).toBe("no-store");
    expect(init?.signal).toBeInstanceOf(AbortSignal);
  });
});
