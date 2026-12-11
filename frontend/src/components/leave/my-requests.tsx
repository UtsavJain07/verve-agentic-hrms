"use client";

import { useState } from "react";
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { CalendarX2, LoaderCircle, Undo2 } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Tile } from "@/components/verve/tile";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { Holiday, LeaveRequest } from "@/lib/api/types";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { myRequestsOptions } from "@/lib/leave/queries";
import { REQUEST_STATUS_LABELS, REQUEST_STATUS_TONES, formatDays, formatSpan } from "@/lib/time/leave";
import { currentSlot, type ApiClock } from "@/lib/time/queries";
import { leaveActionFor, type LeaveAction } from "@/lib/time/slots";

interface PendingAction {
  request: LeaveRequest;
  action: Exclude<LeaveAction, null>;
}

const ACTION_TEXT = {
  cancel: {
    button: "Cancel",
    title: "Cancel this leave?",
    describe: (request: LeaveRequest) =>
      request.status === "pending"
        ? `Your request for ${formatSpan(request)} is withdrawn and your approver no longer sees it.`
        : `Your approved leave for ${formatSpan(request)} is called off, and its ${formatDays(request.days)} go back to your balance.`,
    confirm: "Yes, cancel it",
    pending: "Cancelling…",
    done: "Leave cancelled.",
  },
  withdraw: {
    button: "Withdraw the rest",
    title: "Come back early?",
    describe: (request: LeaveRequest) =>
      `The days of ${formatSpan(request)} still to come go back to your balance; the days already taken stay.`,
    confirm: "Yes, withdraw the rest",
    pending: "Withdrawing…",
    done: "The rest of your leave was withdrawn.",
  },
} as const;

function useLeaveAction() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ request, action }: PendingAction) =>
      unwrap(
        action === "cancel"
          ? api.POST("/leave/requests/{request_id}/cancel", { params: { path: { request_id: request.id } } })
          : api.POST("/leave/requests/{request_id}/withdraw", { params: { path: { request_id: request.id } } }),
      ),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.leave.all }),
        queryClient.invalidateQueries({ queryKey: ["availability"] }),
        queryClient.invalidateQueries({ queryKey: queryKeys.attendance.all }),
      ]),
  });
}

interface MyRequestsProps {
  clock: ApiClock;
  holidays: ReadonlyMap<string, Holiday>;
}

/**
 * The person's own requests, newest first. Each shows only the one thing
 * that can still be done with it, worked out the way the API decides it:
 * cancel while it waits or before it starts, withdraw the rest once it has.
 */
export function MyRequests({ clock, holidays }: MyRequestsProps) {
  const query = useInfiniteQuery(myRequestsOptions());
  const now = currentSlot(clock, useMinuteClock());
  const daysOff = new Set([...holidays.values()].filter((holiday) => !holiday.optional).map((holiday) => holiday.date));
  const [confirming, setConfirming] = useState<PendingAction | null>(null);
  const act = useLeaveAction();

  function confirm() {
    if (confirming === null) {
      return;
    }
    act.mutate(confirming, {
      onSuccess: () => {
        toast.success(ACTION_TEXT[confirming.action].done);
        setConfirming(null);
      },
    });
  }

  const requests = query.data?.pages.flatMap((page) => page.items) ?? null;

  return (
    <section aria-labelledby="requests-heading" className="flex flex-col gap-grout">
      <div className="flex flex-col gap-1">
        <h2 id="requests-heading" className="text-xl text-fg">
          Your requests
        </h2>
        <p className="text-md text-fg-muted">Newest first. Each one shows what you can still do with it.</p>
      </div>
      <Tile tilt={false}>
        {query.isError ? (
          <InlineProblem error={query.error} onRetry={() => void query.refetch()} />
        ) : requests === null ? (
          <div className="flex flex-col gap-1.5">
            {Array.from({ length: 5 }, (_, index) => (
              <Skeleton key={index} className="h-14" />
            ))}
          </div>
        ) : requests.length === 0 ? (
          <p className="py-6 text-center text-md text-fg-muted">No requests yet. When you apply for leave, it shows up here.</p>
        ) : (
          <ul aria-labelledby="requests-heading" className="flex flex-col divide-y divide-grout">
            {requests.map((request) => {
              const action = leaveActionFor(request, now, daysOff);
              return (
                <li key={request.id} data-testid="leave-request" data-code={request.code} data-status={request.status} className="flex flex-wrap items-center gap-x-5 gap-y-2 py-3">
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <p className="text-base text-fg">
                      <span className="font-medium">{request.leave_type.name}</span>
                      <span className="text-fg-muted"> · {formatDays(request.days)}</span>
                    </p>
                    <p className="text-sm text-fg-muted">
                      {formatSpan(request)} <span className="font-mono">{request.code}</span>
                    </p>
                  </div>
                  <Badge tone={REQUEST_STATUS_TONES[request.status]}>{REQUEST_STATUS_LABELS[request.status]}</Badge>
                  <div className="flex w-44 justify-end">
                    {action && (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={() => {
                          act.reset();
                          setConfirming({ request, action });
                        }}
                        aria-label={`${ACTION_TEXT[action].button}: ${request.leave_type.name}, ${formatSpan(request)}`}
                      >
                        {action === "cancel" ? <CalendarX2 aria-hidden /> : <Undo2 aria-hidden />}
                        {ACTION_TEXT[action].button}
                      </Button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {query.hasNextPage && (
          <Button type="button" variant="ghost" className="mt-3 self-center" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
            {query.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
            Show older requests
          </Button>
        )}
      </Tile>

      {confirming && (
        <ConfirmDialog
          title={ACTION_TEXT[confirming.action].title}
          description={ACTION_TEXT[confirming.action].describe(confirming.request)}
          confirmLabel={ACTION_TEXT[confirming.action].confirm}
          pendingLabel={ACTION_TEXT[confirming.action].pending}
          pending={act.isPending}
          onConfirm={confirm}
          onCancel={() => setConfirming(null)}
          alert={act.isError ? <InlineProblem error={act.error} /> : null}
        />
      )}
    </section>
  );
}
