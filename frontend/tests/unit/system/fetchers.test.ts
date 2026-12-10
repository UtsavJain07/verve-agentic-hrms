import createClient from "openapi-fetch";
import { describe, expect, it, vi } from "vitest";

import type { paths } from "@/lib/api/schema";
import { ProblemError } from "@/lib/problem";
import { fetchMeta, fetchReadiness, isReadyResponse } from "@/lib/system/fetchers";

import { META, UPSTREAM_DOWN, readyReport } from "../../support/fixtures";

/** A real typed client whose network is a stub that always gives `response`. */
function clientAnswering(response: Response | Error) {
  const fetchStub = vi.fn<typeof fetch>(() =>
    response instanceof Error ? Promise.reject(response) : Promise.resolve(response),
  );
  return createClient<paths>({ baseUrl: "http://web.test/api/proxy", fetch: fetchStub });
}

const json = (body: unknown, status: number, contentType = "application/json") =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": contentType } });

describe("fetchReadiness", () => {
  it("returns the report of a ready API", async () => {
    const result = await fetchReadiness(clientAnswering(json(readyReport(), 200)));
    expect(result).toMatchObject({ kind: "report", report: { status: "ready" } });
  });

  it("returns the report carried by a 503", async () => {
    const result = await fetchReadiness(clientAnswering(json(readyReport({ status: "not_ready" }), 503)));
    expect(result).toMatchObject({ kind: "report", report: { status: "not_ready" } });
  });

  it("returns the proxy's problem when the API is unreachable", async () => {
    const result = await fetchReadiness(clientAnswering(json(UPSTREAM_DOWN, 502, "application/problem+json")));
    expect(result).toMatchObject({ kind: "problem", problem: UPSTREAM_DOWN });
  });

  it("describes an error answer without problem details", async () => {
    const result = await fetchReadiness(clientAnswering(new Response("Bad gateway", { status: 504 })));
    expect(result).toMatchObject({ kind: "problem", problem: { status: 504, title: "Unexpected answer" } });
  });

  it("reports offline when no answer comes back at all", async () => {
    expect(await fetchReadiness(clientAnswering(new TypeError("Failed to fetch")))).toEqual({ kind: "offline" });
  });
});

describe("fetchMeta", () => {
  it("returns the build details", async () => {
    expect(await fetchMeta(clientAnswering(json(META, 200)))).toEqual(META);
  });

  it("throws the problem when the API is unreachable", async () => {
    const failure = fetchMeta(clientAnswering(json(UPSTREAM_DOWN, 502, "application/problem+json")));
    await expect(failure).rejects.toBeInstanceOf(ProblemError);
    await expect(failure).rejects.toMatchObject({ problem: UPSTREAM_DOWN });
  });
});

describe("isReadyResponse", () => {
  it("tells a readiness report from a problem", () => {
    expect(isReadyResponse(readyReport())).toBe(true);
    expect(isReadyResponse(UPSTREAM_DOWN)).toBe(false);
    expect(isReadyResponse({ status: "ready" })).toBe(false);
    expect(isReadyResponse(null)).toBe(false);
  });
});
