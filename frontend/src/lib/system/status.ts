import { PROBLEM_TYPES } from "@/lib/bff/problem-types";

import type {
  CheckStatus,
  ComponentId,
  ComponentStatus,
  OverallState,
  ReadinessResult,
  ReadyStatus,
} from "./types";

/*
 * Pure functions that turn a readiness poll into what the status page shows.
 * Keeping them free of React makes every outcome easy to unit test.
 */

export const COMPONENT_NAMES: Record<ComponentId, string> = {
  web: "Web",
  api: "API",
  database: "Database",
  migrations: "Migrations",
  redis: "Redis",
  jobs: "Jobs",
};

export const CHECK_STATUS_LABELS: Record<CheckStatus, string> = {
  ok: "Operational",
  error: "Failing",
  disabled: "Disabled",
  pending: "Pending",
  unknown: "Unknown",
  degraded: "Degraded",
};

const OVERALL_FROM_REPORT: Record<ReadyStatus, OverallState> = {
  ready: "operational",
  degraded: "degraded",
  not_ready: "not_ready",
};

function isUpstreamDown(result: ReadinessResult): boolean {
  return result.kind === "problem" && result.problem.type === PROBLEM_TYPES.upstreamUnavailable;
}

export function deriveOverallState(result: ReadinessResult | undefined): OverallState {
  if (result === undefined) {
    return "checking";
  }
  switch (result.kind) {
    case "report":
      return OVERALL_FROM_REPORT[result.report.status];
    case "problem":
      // The API was reached but answered with an error: it is up, yet not ready.
      return isUpstreamDown(result) ? "unreachable" : "not_ready";
    case "offline":
      return "offline";
  }
}

function component(
  id: ComponentId,
  status: CheckStatus,
  detail?: string | null,
  latencyMs?: number | null,
): ComponentStatus {
  return { id, name: COMPONENT_NAMES[id], status, detail: detail ?? null, latencyMs: latencyMs ?? null };
}

/** The checks that only the API can answer for, while it cannot be asked. */
function awaitingApi(detail: string): ComponentStatus[] {
  return [
    component("database", "unknown", detail),
    component("migrations", "unknown", detail),
    component("redis", "unknown", detail),
    component("jobs", "unknown", detail),
  ];
}

/** One entry per tile, always in the same order: Web, API, Database, Migrations, Redis, Jobs. */
export function deriveComponents(result: ReadinessResult): ComponentStatus[] {
  switch (result.kind) {
    case "report": {
      const { database, migrations, redis, jobs } = result.report.checks;
      return [
        component("web", "ok"),
        component("api", "ok", null, result.roundTripMs),
        component("database", database.status, database.detail, database.latency_ms),
        {
          ...component("migrations", migrations.status, migrations.detail, migrations.latency_ms),
          revision: { current: migrations.current, head: migrations.head },
        },
        component("redis", redis.status, redis.detail, redis.latency_ms),
        {
          ...component("jobs", jobs.status, jobs.detail, jobs.latency_ms),
          workers: { count: jobs.workers, lastHeartbeatAt: jobs.last_heartbeat_at },
        },
      ];
    }
    case "problem":
      return [
        component("web", "ok"),
        component("api", "error", isUpstreamDown(result) ? "unreachable" : result.problem.title),
        ...awaitingApi("waiting for the API"),
      ];
    case "offline":
      return [
        component("web", "error", "unreachable"),
        component("api", "unknown", "waiting for the web app"),
        ...awaitingApi("waiting for the web app"),
      ];
  }
}

/** Checks that stop Verve serving requests. */
const BLOCKING: readonly CheckStatus[] = ["error", "pending"];
/** Checks that need attention while Verve keeps serving: a degraded check is not a failed one. */
const NEEDS_ATTENTION: readonly CheckStatus[] = [...BLOCKING, "degraded"];

function listFailing(components: readonly ComponentStatus[], statuses: readonly CheckStatus[]): string {
  return components
    .filter((item) => statuses.includes(item.status))
    .map((item) => `${item.name} (${item.detail ?? CHECK_STATUS_LABELS[item.status].toLowerCase()})`)
    .join(", ");
}

/** The banner's headline and one-sentence explanation. */
export function describeOverall(
  state: OverallState,
  components: readonly ComponentStatus[],
): { title: string; description: string } {
  switch (state) {
    case "checking":
      return { title: "Checking systems", description: "Asking every part of Verve how it is doing." };
    case "operational":
      return { title: "All systems operational", description: "Every required check is passing." };
    case "degraded":
      return {
        title: "Degraded",
        description: `Verve is serving requests, but some checks need attention: ${listFailing(components, NEEDS_ATTENTION)}.`,
      };
    case "not_ready":
      return {
        title: "Not ready",
        description: `Verve cannot serve requests until these pass: ${listFailing(components, BLOCKING)}.`,
      };
    case "unreachable":
      return { title: "API unreachable", description: "This web app is running, but it cannot reach the API." };
    case "offline":
      return { title: "Connection lost", description: "Your browser cannot reach Verve right now. It keeps trying." };
  }
}
