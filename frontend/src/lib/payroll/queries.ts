import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys, type AnomalyFilters, type PayslipsParams, type RunPayslipsParams } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { AnomalySeverity, AnomalyStatus, PayrollRun } from "@/lib/api/types";

/*
 * The data the payroll and payslip pages read, as TanStack Query options, so
 * every component asking for the same thing shares one request and one
 * cache entry. A run's key covers its summary, anomalies and payslips, so
 * the live connection refreshes all of them when the run moves on.
 */

export const RUNS_PAGE_SIZE = 24;
export const RUN_PAYSLIPS_PAGE_SIZE = 50;
export const PAYSLIPS_PAGE_SIZE = 24;

/** While a run computes it is read again this often too, in case the live connection is down. */
export const COMPUTING_POLL_MS = 4_000;

/** Every run, newest period first, a page at a time. */
export function runsOptions() {
  return infiniteQueryOptions({
    queryKey: queryKeys.payroll.runs,
    queryFn: ({ pageParam, signal }) =>
      unwrap(api.GET("/payroll/runs", { params: { query: { cursor: pageParam ?? undefined, limit: RUNS_PAGE_SIZE } }, signal })),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    refetchInterval: (query) => (query.state.data?.pages.some((page) => page.items.some(isComputing)) ? COMPUTING_POLL_MS : false),
  });
}

function isComputing(run: PayrollRun): boolean {
  return run.status === "computing";
}

/** One run, with its version (for If-Match) and what the signed-in person may do to it now. */
export function runOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.payroll.run(id),
    queryFn: ({ signal }) => unwrap(api.GET("/payroll/runs/{run_id}", { params: { path: { run_id: id } }, signal })),
    refetchInterval: (query) => (query.state.data && isComputing(query.state.data) ? COMPUTING_POLL_MS : false),
  });
}

/** A computed run's totals, by department and by payslip line. */
export function summaryOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.payroll.summary(id),
    queryFn: ({ signal }) => unwrap(api.GET("/payroll/runs/{run_id}/summary", { params: { path: { run_id: id } }, signal })),
  });
}

/** A run's anomalies (all of them unless filtered); the API sends them as one list. */
export function anomaliesOptions(id: string, filters: AnomalyFilters = {}) {
  return queryOptions({
    queryKey: queryKeys.payroll.anomalies(id, filters),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/payroll/runs/{run_id}/anomalies", {
          params: {
            path: { run_id: id },
            query: { status: filters.status as AnomalyStatus | undefined, severity: filters.severity as AnomalySeverity | undefined },
          },
          signal,
        }),
      ),
  });
}

/** A run's payslips, filtered by department and a search, a page at a time. */
export function runPayslipsOptions(id: string, params: RunPayslipsParams) {
  return infiniteQueryOptions({
    queryKey: queryKeys.payroll.runPayslips(id, params),
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/payroll/runs/{run_id}/payslips", {
          params: {
            path: { run_id: id },
            query: { department: params.department || undefined, q: params.q || undefined, cursor: pageParam ?? undefined, limit: RUN_PAYSLIPS_PAGE_SIZE },
          },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}

/** The rules file of a financial year ("FY2026-27"); it changes only when a new file is deployed. */
export function rulesOptions(fy: string) {
  return queryOptions({
    queryKey: queryKeys.payroll.rules(fy),
    queryFn: ({ signal }) => unwrap(api.GET("/payroll/rules/{fy}", { params: { path: { fy } }, signal })),
    staleTime: 10 * 60_000,
  });
}

/** Payslips, newest first: your own, or (for HR) someone else's by employee id. */
export function payslipsOptions(params: PayslipsParams) {
  return infiniteQueryOptions({
    queryKey: queryKeys.payslips.list(params),
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/payslips", {
          params: { query: { employee: params.employee, fy: params.fy, cursor: pageParam ?? undefined, limit: PAYSLIPS_PAGE_SIZE } },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}

/** One payslip in full: lines, the tax projection and the person as they were that month. */
export function payslipOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.payslips.detail(id),
    queryFn: ({ signal }) => unwrap(api.GET("/payslips/{payslip_id}", { params: { path: { payslip_id: id } }, signal })),
  });
}

/**
 * Someone's payslips read by an admin, who must give a reason each time (the
 * API records it in the audit log). Never cached: another look is another
 * read, with its own reason.
 */
export function readPayslipsWithReason(employee: string, reason: string, cursor: string | null = null) {
  return unwrap(
    api.GET("/payslips", { params: { query: { employee, break_glass_reason: reason, cursor: cursor ?? undefined, limit: PAYSLIPS_PAGE_SIZE } } }),
  );
}

/** One payslip read by an admin with a reason, as readPayslipsWithReason. */
export function readPayslipWithReason(id: string, reason: string) {
  return unwrap(api.GET("/payslips/{payslip_id}", { params: { path: { payslip_id: id }, query: { break_glass_reason: reason } } }));
}

/** The signed-in person's own bank account changes, newest first. */
export function myBankChangesOptions() {
  return queryOptions({
    queryKey: queryKeys.bankChanges,
    queryFn: ({ signal }) => unwrap(api.GET("/me/bank-account-changes", { signal })),
  });
}
