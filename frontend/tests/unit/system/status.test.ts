import { describe, expect, it } from "vitest";

import { deriveComponents, deriveOverallState, describeOverall } from "@/lib/system/status";
import type { ReadinessResult } from "@/lib/system/types";

import { UPSTREAM_DOWN, readyReport } from "../../support/fixtures";

const ready: ReadinessResult = { kind: "report", report: readyReport(), roundTripMs: 12 };
const degraded: ReadinessResult = {
  kind: "report",
  roundTripMs: 15,
  report: readyReport({
    status: "degraded",
    checks: { ...readyReport().checks, redis: { status: "error", latency_ms: 1000, detail: "timed out" } },
  }),
};
const notReady: ReadinessResult = {
  kind: "report",
  roundTripMs: 9,
  report: readyReport({
    status: "not_ready",
    checks: {
      ...readyReport().checks,
      migrations: { status: "pending", latency_ms: 1.1, detail: "migrations pending", current: null, head: "0001" },
    },
  }),
};
const noWorker: ReadinessResult = {
  kind: "report",
  roundTripMs: 11,
  report: readyReport({
    status: "degraded",
    checks: {
      ...readyReport().checks,
      jobs: { status: "degraded", latency_ms: 2.2, detail: "no worker running", last_heartbeat_at: null, workers: 0 },
    },
  }),
};
const unreachable: ReadinessResult = { kind: "problem", problem: UPSTREAM_DOWN, roundTripMs: 4 };
const apiFailed: ReadinessResult = {
  kind: "problem",
  problem: { type: "urn:verve:problem:internal", title: "Internal error", status: 500 },
  roundTripMs: 6,
};

describe("deriveOverallState", () => {
  it.each([
    ["no answer yet", undefined, "checking"],
    ["a ready report", ready, "operational"],
    ["a degraded report", degraded, "degraded"],
    ["a not-ready report (503)", notReady, "not_ready"],
    ["the proxy's upstream problem (502)", unreachable, "unreachable"],
    ["any other problem", apiFailed, "not_ready"],
    ["no HTTP answer at all", { kind: "offline" } as const, "offline"],
  ])("maps %s", (_label, result, expected) => {
    expect(deriveOverallState(result)).toBe(expected);
  });
});

describe("deriveComponents", () => {
  it("always lists the same six checks in order", () => {
    for (const result of [ready, degraded, notReady, unreachable, apiFailed, { kind: "offline" } as const]) {
      expect(deriveComponents(result).map((component) => component.name)).toEqual([
        "Web",
        "API",
        "Database",
        "Migrations",
        "Redis",
        "Jobs",
      ]);
    }
  });

  it("takes check results, latencies and revisions from the report", () => {
    const [web, api, database, migrations, redis] = deriveComponents(notReady);
    expect(web).toMatchObject({ status: "ok" });
    expect(api).toMatchObject({ status: "ok", latencyMs: 9 });
    expect(database).toMatchObject({ status: "ok", latencyMs: 1.8 });
    expect(migrations).toMatchObject({
      status: "pending",
      detail: "migrations pending",
      revision: { current: null, head: "0001" },
    });
    expect(redis).toMatchObject({ status: "ok" });
  });

  it("reports how many workers are alive and when one last checked in", () => {
    expect(deriveComponents(ready)[5]).toMatchObject({
      id: "jobs",
      status: "ok",
      workers: { count: 1, lastHeartbeatAt: "2026-12-10T04:29:55Z" },
    });
    expect(deriveComponents(noWorker)[5]).toMatchObject({
      status: "degraded",
      detail: "no worker running",
      workers: { count: 0, lastHeartbeatAt: null },
    });
  });

  it("marks the API as failing and the rest unknown when the API is unreachable", () => {
    const [web, api, ...rest] = deriveComponents(unreachable);
    expect(web?.status).toBe("ok");
    expect(api).toMatchObject({ status: "error", detail: "unreachable" });
    expect(rest.every((component) => component.status === "unknown")).toBe(true);
  });

  it("uses the problem title when the API answered with an error", () => {
    expect(deriveComponents(apiFailed)[1]).toMatchObject({ status: "error", detail: "Internal error" });
  });

  it("marks the web app itself as unreachable when the browser is offline", () => {
    const [web, ...rest] = deriveComponents({ kind: "offline" });
    expect(web).toMatchObject({ status: "error", detail: "unreachable" });
    expect(rest.every((component) => component.status === "unknown")).toBe(true);
  });
});

describe("describeOverall", () => {
  it("names each failing check and its reason", () => {
    const { title, description } = describeOverall("degraded", deriveComponents(degraded));
    expect(title).toBe("Degraded");
    expect(description).toContain("Redis (timed out)");
  });

  it("treats a missing worker as degraded, never as down", () => {
    expect(deriveOverallState(noWorker)).toBe("degraded");
    const { title, description } = describeOverall("degraded", deriveComponents(noWorker));
    expect(title).toBe("Degraded");
    expect(description).toContain("Verve is serving requests");
    expect(description).toContain("Jobs (no worker running)");
  });

  it("lists only blocking checks when Verve is not ready", () => {
    const components = deriveComponents({
      ...notReady,
      report: { ...notReady.report, checks: { ...notReady.report.checks, jobs: noWorker.report.checks.jobs } },
    } as ReadinessResult);
    const { description } = describeOverall("not_ready", components);
    expect(description).toContain("Migrations (migrations pending)");
    expect(description).not.toContain("Jobs");
  });

  it("lists pending checks as blocking readiness", () => {
    expect(describeOverall("not_ready", deriveComponents(notReady)).description).toContain(
      "Migrations (migrations pending)",
    );
  });

  it("has a headline for every state", () => {
    expect(describeOverall("operational", []).title).toBe("All systems operational");
    expect(describeOverall("unreachable", []).title).toBe("API unreachable");
    expect(describeOverall("offline", []).title).toBe("Connection lost");
    expect(describeOverall("checking", []).title).toBe("Checking systems");
  });
});
