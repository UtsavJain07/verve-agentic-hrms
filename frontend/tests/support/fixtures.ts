import type { MetaResponse, ReadyResponse } from "@/lib/system/types";

/** A readiness report as the API sends it, with every check passing unless overridden. */
export function readyReport(overrides: Partial<ReadyResponse> = {}): ReadyResponse {
  return {
    status: "ready",
    checked_at: "2026-12-10T04:30:00.001Z",
    checks: {
      database: { status: "ok", latency_ms: 1.8, detail: null },
      migrations: { status: "ok", latency_ms: 0.9, detail: null, current: "0001", head: "0001" },
      redis: { status: "ok", latency_ms: 0.4, detail: null },
      jobs: { status: "ok", latency_ms: 1.1, detail: null, last_heartbeat_at: "2026-12-10T04:29:55Z", workers: 1 },
    },
    ...overrides,
  };
}

export const META: MetaResponse = {
  name: "Verve",
  version: "0.1.0",
  commit: "0123456789abcdef0123456789abcdef01234567",
  profile: "dev",
  llm_mode: "live",
  ai: { mode: "live", record_source: "live", reranker_enabled: true },
  api_version: "v1",
  clock: { frozen: false, now: "2026-12-10T04:30:05Z", today: "2026-12-10", timezone: "Asia/Kolkata" },
};

/** The 502 the proxy sends when the API is down. */
export const UPSTREAM_DOWN = {
  type: "urn:verve:problem:upstream-unavailable",
  title: "API unavailable",
  status: 502,
  detail: "The web app could not reach the Verve API.",
};
