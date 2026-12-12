"use client";

import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { BulkAnomalyResult, PayrollRun } from "@/lib/api/types";
import type { AnomalyView, RunAction } from "@/lib/payroll/views";

/*
 * The changes the payroll pages make. Every step names the run's version
 * (If-Match), so a run that moved on meanwhile is refused instead of being
 * changed unseen; creating a run carries an Idempotency-Key, so a retried
 * click creates one run.
 */

/** What every change to a run makes stale: the run (with its summary, anomalies and payslips), the list and the inbox. */
function refreshRun(queryClient: QueryClient, runId: string): Promise<unknown> {
  return Promise.all(
    [queryKeys.payroll.run(runId), queryKeys.payroll.runs, queryKeys.approvals.all, queryKeys.payslips.all].map((queryKey) =>
      queryClient.invalidateQueries({ queryKey }),
    ),
  );
}

export interface RunStepInput {
  run: { id: string; version: number };
  step: RunAction;
  /** Submit for review: an optional note; reopen: the required one. */
  note?: string | null;
}

function takeStep({ run, step, note }: RunStepInput): Promise<PayrollRun> {
  const params = { path: { run_id: run.id }, header: { "If-Match": ifMatch(run.version) } };
  switch (step) {
    case "compute":
      return unwrap(api.POST("/payroll/runs/{run_id}/compute", { params }));
    case "submit_review":
      return unwrap(api.POST("/payroll/runs/{run_id}/submit-review", { params, body: { note: note?.trim() || null } }));
    case "finalize":
      return unwrap(api.POST("/payroll/runs/{run_id}/finalize", { params }));
    case "reopen":
      return unwrap(api.POST("/payroll/runs/{run_id}/reopen", { params, body: { note: note?.trim() ?? "" } }));
    case "mark_paid":
      return unwrap(api.POST("/payroll/runs/{run_id}/mark-paid", { params }));
  }
}

/** Moves a run one step: compute, submit for review, finalize, reopen or mark paid. */
export function useRunStep() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: takeStep,
    onSuccess: (run) => {
      queryClient.setQueryData(queryKeys.payroll.run(run.id), run);
    },
    onSettled: (_run, _error, { run }) => refreshRun(queryClient, run.id),
  });
}

/** Starts the run of a month; the key is made once per dialog, so sending twice creates one run. */
export function useCreateRun() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ period, key }: { period: string; key: string }) =>
      unwrap(api.POST("/payroll/runs", { params: { header: { "Idempotency-Key": key } }, body: { period } })),
    onSuccess: (run) => {
      queryClient.setQueryData(queryKeys.payroll.run(run.id), run);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.payroll.runs }),
  });
}

/** Accepts one anomaly with a note, against the version on screen. */
export function useAcceptAnomaly(runId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ anomaly, note }: { anomaly: AnomalyView; note: string }) =>
      unwrap(
        api.POST("/payroll/anomalies/{anomaly_id}/accept", {
          params: { path: { anomaly_id: anomaly.id }, header: { "If-Match": ifMatch(anomaly.version) } },
          body: { note },
        }),
      ),
    onSettled: () => refreshRun(queryClient, runId),
  });
}

/** The most the API accepts in one request; more go in turns. */
export const BULK_ACCEPT_LIMIT = 100;

/** Accepts several anomalies with one note; each is accepted, or refused, on its own. */
export function useAcceptAnomalies(runId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ anomalies, note }: { anomalies: readonly AnomalyView[]; note: string }): Promise<BulkAnomalyResult> => {
      const total: BulkAnomalyResult = { succeeded: 0, failed: 0, results: [] };
      for (let start = 0; start < anomalies.length; start += BULK_ACCEPT_LIMIT) {
        const items = anomalies.slice(start, start + BULK_ACCEPT_LIMIT).map((anomaly) => ({ id: anomaly.id, version: anomaly.version }));
        const result = await unwrap(api.POST("/payroll/anomalies/accept", { body: { items, note } }));
        total.succeeded += result.succeeded;
        total.failed += result.failed;
        total.results.push(...result.results);
      }
      return total;
    },
    onSettled: () => refreshRun(queryClient, runId),
  });
}
