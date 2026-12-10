import { api, type ApiClient } from "@/lib/api/client";
import { isProblem, ProblemError, type Problem } from "@/lib/problem";

import type { MetaResponse, ReadinessResult, ReadyResponse } from "./types";

const READY_STATUSES: readonly string[] = ["ready", "degraded", "not_ready"];

/** A 503 carries a full readiness report in its body; this tells it apart from a problem. */
export function isReadyResponse(value: unknown): value is ReadyResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    "status" in value &&
    typeof value.status === "string" &&
    READY_STATUSES.includes(value.status) &&
    "checks" in value &&
    typeof value.checks === "object" &&
    value.checks !== null
  );
}

function unexpectedAnswer(status: number): Problem {
  return {
    type: "about:blank",
    title: "Unexpected answer",
    status,
    detail: `The API answered with HTTP ${status} and no problem details.`,
  };
}

/** Polls /health/ready through the proxy and classifies the outcome. Never throws. */
export async function fetchReadiness(client: ApiClient = api): Promise<ReadinessResult> {
  const startedAt = performance.now();
  try {
    const { data, error, response } = await client.GET("/health/ready");
    const roundTripMs = Math.round(performance.now() - startedAt);
    if (data) {
      return { kind: "report", report: data, roundTripMs };
    }
    if (isReadyResponse(error)) {
      return { kind: "report", report: error, roundTripMs };
    }
    return { kind: "problem", problem: isProblem(error) ? error : unexpectedAnswer(response.status), roundTripMs };
  } catch {
    // fetch itself failed: no HTTP answer came back at all.
    return { kind: "offline" };
  }
}

/** Reads /meta through the proxy. Failures throw a ProblemError for the query to hold. */
export async function fetchMeta(client: ApiClient = api): Promise<MetaResponse> {
  const { data, error, response } = await client.GET("/meta");
  if (data) {
    return data;
  }
  throw new ProblemError(isProblem(error) ? error : unexpectedAnswer(response.status));
}
