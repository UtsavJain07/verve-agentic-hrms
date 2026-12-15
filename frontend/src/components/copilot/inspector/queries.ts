import { infiniteQueryOptions, keepPreviousData, queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { CopilotRunOutcome, CopilotRunStatus } from "@/lib/api/types";

/*
 * What the runs list and the Run Inspector read, as TanStack Query options.
 * A run's key is the one its conversation turn uses too, so both share one
 * cache entry.
 */

/** Runs per page; the API allows up to 100. */
export const RUNS_PAGE_SIZE = 25;

/** The runs list's filters, as the API takes them. A type alias, so it fits the query key's record type. */
export type RunsQuery = {
  status?: CopilotRunStatus;
  outcome?: CopilotRunOutcome;
  user_id?: string;
};

/** Runs, newest first, a page at a time: the viewer's own, or (for admins) anyone's. */
export function runsOptions(filters: RunsQuery) {
  return infiniteQueryOptions({
    queryKey: queryKeys.copilot.runs(filters),
    queryFn: ({ pageParam, signal }) =>
      unwrap(api.GET("/copilot/runs", { params: { query: { ...filters, cursor: pageParam ?? undefined, limit: RUNS_PAGE_SIZE } }, signal })),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    // A new filter keeps the old runs on screen (dimmed) until its own arrive.
    placeholderData: keepPreviousData,
  });
}

/** One run in full: its steps, actions, checkpoints and feedback. */
export function runDetailOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.copilot.run(id),
    queryFn: ({ signal }) => unwrap(api.GET("/copilot/runs/{run_id}", { params: { path: { run_id: id } }, signal })),
  });
}

/** Starts a replay of a run from one of its checkpoints; the answer is the new run, in a thread of its own. */
export function replayRun(runId: string, checkpointId: string) {
  return unwrap(api.POST("/copilot/runs/{run_id}/replay", { params: { path: { run_id: runId } }, body: { checkpoint_id: checkpointId } }));
}
