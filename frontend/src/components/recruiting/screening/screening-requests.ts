import { queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { newIdempotencyKey, unwrap } from "@/lib/api/request";
import { BATCH_POLL_MS, isBatchOpen, type ScreeningBatch, type ScreeningList } from "@/lib/recruiting/screening";

/*
 * What the screening page reads and changes. Starting a batch carries an
 * Idempotency-Key, so a double click or a retry never queues two.
 */

/** A job's screenings, ranked, with its latest batch. */
export function screeningsOptions(jobId: string) {
  return queryOptions({
    queryKey: queryKeys.recruitingAi.screenings(jobId),
    queryFn: async ({ signal }): Promise<ScreeningList> =>
      unwrap(api.GET("/recruiting/requisitions/{requisition_id}/screenings", { params: { path: { requisition_id: jobId } }, signal })),
  });
}

/** A batch's progress, asked for every 2 seconds while it is waiting or running. */
export function batchOptions(batchId: string) {
  return queryOptions({
    queryKey: queryKeys.recruitingAi.batch(batchId),
    queryFn: async ({ signal }): Promise<ScreeningBatch> =>
      unwrap(api.GET("/recruiting/screening-batches/{batch_id}", { params: { path: { batch_id: batchId } }, signal })),
    refetchInterval: (query) => (isBatchOpen(query.state.data) ? BATCH_POLL_MS : false),
  });
}

/** Screens the job's applicants (or only `applicationIds`) against its approved rubric, in the background. */
export function startScreening(jobId: string, applicationIds: string[] | null): Promise<ScreeningBatch> {
  return unwrap(
    api.POST("/recruiting/requisitions/{requisition_id}/screenings", {
      params: { path: { requisition_id: jobId }, header: { "Idempotency-Key": newIdempotencyKey() } },
      body: applicationIds === null ? {} : { application_ids: applicationIds },
    }),
  );
}

/** Turns blind screening on or off for the job. */
export function setBlindScreening(jobId: string, blind: boolean): Promise<{ blind_screening: boolean }> {
  return unwrap(
    api.PUT("/recruiting/requisitions/{requisition_id}/screening-settings", {
      params: { path: { requisition_id: jobId } },
      body: { blind_screening: blind },
    }),
  );
}
