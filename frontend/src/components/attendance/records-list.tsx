"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FilePenLine, Undo2 } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tile } from "@/components/verve/tile";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { AttendanceDay, Regularisation } from "@/lib/api/types";
import { canRegularise, formatClock, formatDuration, statusOf } from "@/lib/time/attendance";
import { formatDayShort, formatMonth } from "@/lib/time/calendar";

import { StatusMark } from "./status-mark";

interface RecordsListProps {
  month: string;
  days: readonly AttendanceDay[] | null;
  today: string;
  timeZone: string;
  /** Corrections still waiting for a decision. */
  pending: readonly Regularisation[];
  onCorrect: (day: AttendanceDay) => void;
}

/** The days of the month that have something to say: worked, on leave, absent or needing a correction. */
function recordedDays(days: readonly AttendanceDay[], today: string): AttendanceDay[] {
  return days
    .filter((day) => day.date <= today && day.status !== null && day.status !== "weekend")
    .toReversed();
}

function useCancelCorrection() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.POST("/attendance/regularisations/{regularisation_id}/cancel", { params: { path: { regularisation_id: id } } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.attendance.all }),
  });
}

/** The month's records as a table, newest first, with corrections to ask for or withdraw. */
export function RecordsList({ month, days, today, timeZone, pending, onCorrect }: RecordsListProps) {
  const cancel = useCancelCorrection();
  const rows = days === null ? null : recordedDays(days, today);
  const pendingByDate = new Map(pending.map((item) => [item.work_date, item]));

  return (
    <Tile tilt={false}>
      <section aria-labelledby="records-heading" className="flex flex-col gap-4">
        <div className="flex flex-col gap-1">
          <h2 id="records-heading" className="text-xl text-fg">
            Records
          </h2>
          <p className="text-md text-fg-muted">Every working day of {formatMonth(month)} so far, newest first.</p>
        </div>
        {cancel.isError && <InlineProblem error={cancel.error} />}
        {rows === null ? (
          <div className="flex flex-col gap-1.5">
            {Array.from({ length: 6 }, (_, index) => (
              <Skeleton key={index} className="h-12" />
            ))}
          </div>
        ) : rows.length === 0 ? (
          <p className="rounded-tile border border-dashed border-grout-strong px-4 py-6 text-center text-md text-fg-muted">
            No records in {formatMonth(month)} yet.
          </p>
        ) : (
          <div role="region" aria-labelledby="records-heading" tabIndex={0} className="-mx-1 overflow-x-auto px-1">
            <table className="w-full min-w-[40rem] text-left text-md">
              <thead className="text-sm text-fg-muted">
                <tr className="border-b border-grout">
                  <th scope="col" className="py-2 pr-4 font-medium">Day</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Status</th>
                  <th scope="col" className="py-2 pr-4 font-medium">In</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Out</th>
                  <th scope="col" className="py-2 pr-4 font-medium">Worked</th>
                  <th scope="col" className="py-2 text-right font-medium">
                    <span className="sr-only">Correction</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((day) => {
                  const waiting = pendingByDate.get(day.date);
                  return (
                    <tr key={day.date} className="border-b border-grout last:border-b-0">
                      <th scope="row" className="py-2.5 pr-4 font-normal whitespace-nowrap text-fg">
                        {formatDayShort(day.date)}
                      </th>
                      <td className="py-2.5 pr-4">
                        <StatusMark status={statusOf(day)} />
                      </td>
                      <td className="py-2.5 pr-4 font-mono text-fg-muted tabular-nums">{day.check_in ? formatClock(day.check_in, timeZone) : "–"}</td>
                      <td className="py-2.5 pr-4 font-mono text-fg-muted tabular-nums">{day.check_out ? formatClock(day.check_out, timeZone) : "–"}</td>
                      <td className="py-2.5 pr-4 text-fg-muted">{typeof day.minutes === "number" ? formatDuration(day.minutes) : "–"}</td>
                      <td className="py-2 text-right">
                        {waiting ? (
                          <span className="inline-flex items-center gap-2">
                            <Badge tone="warning">Correction waiting</Badge>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={cancel.isPending}
                              onClick={() => cancel.mutate(waiting.id)}
                              aria-label={`Withdraw the correction for ${formatDayShort(day.date)}`}
                            >
                              <Undo2 aria-hidden />
                              Withdraw
                            </Button>
                          </span>
                        ) : (
                          canRegularise(day, today) && (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => onCorrect(day)}
                              aria-label={`Request a correction for ${formatDayShort(day.date)}`}
                            >
                              <FilePenLine aria-hidden />
                              Correct
                            </Button>
                          )
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </Tile>
  );
}
