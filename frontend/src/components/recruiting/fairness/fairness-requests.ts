import { queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { newIdempotencyKey, unwrap } from "@/lib/api/request";
import { AUDIT_POLL_MS, isAuditOpen, type FairnessAudit, type FairnessAuditSummary } from "@/lib/recruiting/fairness";

/*
 * What the fairness page reads and starts. Starting an audit carries an
 * Idempotency-Key, so a double click or a retry never queues two.
 */

/** A job's audits, newest first. */
export function auditsOptions(jobId: string) {
  return queryOptions({
    queryKey: queryKeys.recruitingAi.audits(jobId),
    queryFn: async ({ signal }): Promise<FairnessAuditSummary[]> =>
      unwrap(api.GET("/recruiting/requisitions/{requisition_id}/fairness-audits", { params: { path: { requisition_id: jobId } }, signal })),
  });
}

/** One audit with its report, asked for every 2 seconds while it is waiting or running. */
export function auditOptions(auditId: string) {
  return queryOptions({
    queryKey: queryKeys.recruitingAi.audit(auditId),
    queryFn: async ({ signal }): Promise<FairnessAudit> =>
      unwrap(api.GET("/recruiting/fairness-audits/{audit_id}", { params: { path: { audit_id: auditId } }, signal })),
    refetchInterval: (query) => (isAuditOpen(query.state.data) ? AUDIT_POLL_MS : false),
  });
}

/** Audits `sampleSize` of the job's screened resumes, in the background. */
export function startAudit(jobId: string, sampleSize: number): Promise<FairnessAudit> {
  return unwrap(
    api.POST("/recruiting/requisitions/{requisition_id}/fairness-audits", {
      params: { path: { requisition_id: jobId }, header: { "Idempotency-Key": newIdempotencyKey() } },
      body: { sample_size: sampleSize },
    }),
  );
}
