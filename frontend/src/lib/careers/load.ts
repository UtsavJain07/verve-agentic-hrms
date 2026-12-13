import "server-only";

import { settle, type Settled } from "@/lib/api/request";
import type { Problem } from "@/lib/problem";
import { publicApi } from "@/lib/server/public-api";

import { toCareerJobPageView, toCareersListView } from "./jobs";
import type { CareerJobPageView, CareersListView } from "./types";

/*
 * What the careers pages read, on the server, as anyone would: publicApi()
 * sends no cookie, token or address of the visitor. Each call waits for a
 * real request, so the prerendered shell never asks the API at build time.
 */

/** What a careers page shows when the API gave no answer at all. */
const UNREACHABLE: Problem = {
  type: "urn:verve:problem:upstream-unavailable",
  title: "Open jobs cannot be shown right now",
  status: 502,
  detail: "The careers page could not reach Verve's API. Try again in a moment.",
};

/** Job ids are UUIDs; anything else cannot be a job, so the API is not even asked. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The open jobs, newest first, with the company's name and whether this is a sandbox. */
export async function loadCareers(): Promise<Settled<CareersListView>> {
  const api = await publicApi();
  const result = await settle(api.GET("/careers/jobs"), UNREACHABLE);
  return result.ok ? { ok: true, data: toCareersListView(result.data) } : result;
}

export type CareerJobResult =
  | { kind: "open"; page: CareerJobPageView }
  /** Not a job, or one that is not open (draft, waiting for approval, on hold or closed). */
  | { kind: "unavailable" }
  | { kind: "failed"; problem: Problem };

/** One open job with its description; closed and unknown jobs are unavailable, alike. */
export async function loadCareerJob(id: string): Promise<CareerJobResult> {
  if (!UUID.test(id)) {
    return { kind: "unavailable" };
  }
  const api = await publicApi();
  const result = await settle(api.GET("/careers/jobs/{job_id}", { params: { path: { job_id: id } } }), UNREACHABLE);
  if (result.ok) {
    return { kind: "open", page: toCareerJobPageView(result.data) };
  }
  return result.problem.status === 404 ? { kind: "unavailable" } : { kind: "failed", problem: result.problem };
}
