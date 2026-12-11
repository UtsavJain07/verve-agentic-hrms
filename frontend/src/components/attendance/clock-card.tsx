"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Building2, House, LogIn, LogOut } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { Skeleton } from "@/components/ui/skeleton";
import { RingGauge } from "@/components/verve/ring-gauge";
import { Tile } from "@/components/verve/tile";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { AttendanceDay, ClockRequest, WorkMode } from "@/lib/api/types";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { WORKDAY_MINUTES, formatClock, formatDuration, isClockedIn, workedMinutes } from "@/lib/time/attendance";
import { formatDayLong } from "@/lib/time/calendar";
import type { ApiClock } from "@/lib/time/queries";

const MODES = [
  { value: "office", label: "Office", icon: Building2 },
  { value: "wfh", label: "Home", icon: House },
] as const;

const MODE_WORDS: Record<WorkMode, string> = { office: "at the office", wfh: "from home" };

function useClockPunch() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ClockRequest) => unwrap(api.POST("/attendance/clock", { body })),
    // Success or not, the day is read again: a refusal usually means the page was out of date.
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.attendance.all }),
  });
}

/** "7:05": hours and minutes as the face of the clock ring. */
function hoursMinutes(minutes: number): string {
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

interface ClockCardProps {
  /** Today's record; null before the first clock-in. */
  day: AttendanceDay | null;
  loading: boolean;
  error: unknown;
  clock: ApiClock;
}

/**
 * Today at a glance: a ring of the time worked against an 8-hour day, which
 * keeps filling while you are clocked in, and the one button that applies
 * now (clock in, as office or home, or clock out).
 */
export function ClockCard({ day, loading, error, clock }: ClockCardProps) {
  const now = useMinuteClock() + clock.offsetMs;
  const [mode, setMode] = useState<WorkMode>("office");
  const punch = useClockPunch();
  const minutes = workedMinutes(day, now);
  const clockedIn = isClockedIn(day);
  const finished = Boolean(day?.check_out);
  const onLeave = day?.status === "on_leave" && !day.check_in;

  const state = onLeave ? "On leave" : finished ? "Done for today" : clockedIn ? "Clocked in" : "Not clocked in";
  const tone = onLeave ? "neutral" : finished ? "success" : clockedIn ? "success" : "warning";

  return (
    <Tile accent={clockedIn ? "jade" : "terracotta"} tilt={false} className="h-full">
      <section aria-labelledby="today-heading" className="flex h-full flex-col gap-6">
        <div className="flex items-start justify-between gap-3">
          <div className="flex flex-col gap-0.5">
            <h2 id="today-heading" className="text-xl text-fg">
              Today
            </h2>
            <p className="text-md text-fg-muted">{formatDayLong(clock.today)}</p>
          </div>
          {loading ? <Skeleton className="h-6 w-28 rounded-chip" /> : <Badge tone={tone}>{state}</Badge>}
        </div>

        <div className="flex justify-center py-2">
          <RingGauge value={minutes} max={WORKDAY_MINUTES} size="lg" tone={clockedIn ? "jade" : "terracotta"}>
            <span aria-hidden className="font-sans text-3xl font-semibold tracking-tight text-fg tabular-nums">
              {hoursMinutes(minutes)}
            </span>
            <span className="sr-only">Worked {formatDuration(minutes)}</span>
            <span className="text-sm text-fg-muted">of an 8 h day</span>
          </RingGauge>
        </div>

        <dl className="grid grid-cols-3 gap-3 border-t border-grout pt-4 text-center">
          <Fact label="In" value={day?.check_in ? formatClock(day.check_in, clock.timeZone) : "–"} />
          <Fact label="Out" value={day?.check_out ? formatClock(day.check_out, clock.timeZone) : "–"} />
          <Fact label="Where" value={day?.mode ? (day.mode === "wfh" ? "Home" : "Office") : "–"} />
        </dl>

        <div className="mt-auto flex flex-col gap-3">
          {loading ? (
            <Skeleton className="h-24" />
          ) : error ? (
            <InlineProblem error={error} />
          ) : onLeave ? (
            <p className="text-md text-fg-muted">You are on leave today. Enjoy the day off.</p>
          ) : finished ? (
            <p className="text-md text-fg-muted">
              You worked {formatDuration(minutes)} {day?.mode ? MODE_WORDS[day.mode] : ""} today.
            </p>
          ) : clockedIn ? (
            <Button size="lg" variant="secondary" disabled={punch.isPending} onClick={() => punch.mutate({ action: "out", mode })}>
              <LogOut aria-hidden />
              {punch.isPending ? "Clocking out…" : "Clock out"}
            </Button>
          ) : (
            <>
              <SegmentedChoice legend="Where you work today" choices={MODES} value={mode} onChange={setMode} disabled={punch.isPending} />
              <Button size="lg" disabled={punch.isPending} onClick={() => punch.mutate({ action: "in", mode })}>
                <LogIn aria-hidden />
                {punch.isPending ? "Clocking in…" : "Clock in"}
              </Button>
            </>
          )}
          {punch.isError && <InlineProblem error={punch.error} />}
        </div>
      </section>
    </Tile>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-fg-muted">{label}</dt>
      <dd className="font-mono text-md text-fg tabular-nums">{value}</dd>
    </div>
  );
}
