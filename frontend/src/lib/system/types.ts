import type { components } from "@/lib/api/schema";
import type { Problem } from "@/lib/problem";

export type ReadyResponse = components["schemas"]["ReadyResponse"];
export type ReadyStatus = components["schemas"]["ReadyStatus"];
export type CheckStatus = components["schemas"]["CheckStatus"];
export type MetaResponse = components["schemas"]["MetaResponse"];

/**
 * Everything a readiness poll can end in. The poll never throws: each outcome
 * is data the status page knows how to show.
 */
export type ReadinessResult =
  /** The API answered with its report: 200 when ready or degraded, 503 when not ready. */
  | { kind: "report"; report: ReadyResponse; roundTripMs: number }
  /** An error answer: the proxy could not reach the API (502), or the API failed. */
  | { kind: "problem"; problem: Problem; roundTripMs: number }
  /** No answer at all: the browser could not reach this web app. */
  | { kind: "offline" };

/** The one-word verdict for the whole system, shown in the status banner. */
export type OverallState = "checking" | "operational" | "degraded" | "not_ready" | "unreachable" | "offline";

export type ComponentId = "web" | "api" | "database" | "migrations" | "redis" | "jobs";

/** One tile on the status page. */
export interface ComponentStatus {
  id: ComponentId;
  name: string;
  status: CheckStatus;
  /** A short generic phrase such as "unreachable" or "not configured". */
  detail: string | null;
  /** Measured latency of the check, or the browser's round trip for the API. */
  latencyMs: number | null;
  /** Schema revisions, for the migrations check only: where the database is, and the newest this build knows. */
  revision?: { current: string | null; head: string };
  /** For the jobs check only: how many workers are alive, and when one last checked in. */
  workers?: { count: number; lastHeartbeatAt: string | null };
}
