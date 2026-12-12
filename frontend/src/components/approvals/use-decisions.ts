"use client";

import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { Approval, Decision } from "@/lib/api/types";
import { approvalDetailOptions } from "@/lib/approvals/queries";

/**
 * The version to decide against: the newer of the card's detail and the
 * inbox entry. Versions only grow, so the larger one is what was last read.
 */
function versionOf(queryClient: QueryClient, approval: Approval): number {
  const detail = queryClient.getQueryData(approvalDetailOptions(approval.id).queryKey);
  return Math.max(approval.version, detail?.version ?? 0);
}

/**
 * Everything a decision changes besides the inbox itself: the history, the
 * request's status, the requester's balance and who is out, and a payroll
 * run with its payslips. The inbox catches up once the decided card has
 * left, so its counter ticks then.
 */
export function refreshAroundDecision(queryClient: QueryClient): Promise<unknown> {
  return Promise.all(
    [
      queryKeys.approvals.history,
      ["approvals", "detail"],
      queryKeys.leave.all,
      ["availability"],
      queryKeys.attendance.all,
      queryKeys.payroll.all,
      queryKeys.payslips.all,
    ].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
  );
}

export interface DecideInput {
  approval: Approval;
  decision: Decision;
  note: string;
}

/**
 * Approves or rejects one request. It names the version that was read
 * (If-Match), so a request that changed in the meantime is refused with a
 * 412 instead of being decided unseen.
 */
export function useDecide() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ approval, decision, note }: DecideInput) =>
      unwrap(
        api.POST("/approvals/{approval_id}/decide", {
          params: { path: { approval_id: approval.id }, header: { "If-Match": ifMatch(versionOf(queryClient, approval)) } },
          body: { decision, note: note.trim() || null },
        }),
      ),
  });
}

/** Approves several requests at once; each is decided, or fails, on its own. */
export function useBulkApprove() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (approvals: Approval[]) =>
      unwrap(
        api.POST("/approvals/decide", {
          body: {
            decision: "approve",
            note: null,
            items: approvals.map((approval) => ({ id: approval.id, version: versionOf(queryClient, approval) })),
          },
        }),
      ),
    onSettled: () =>
      Promise.all([refreshAroundDecision(queryClient), queryClient.invalidateQueries({ queryKey: queryKeys.approvals.inbox })]),
  });
}
