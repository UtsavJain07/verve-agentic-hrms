"use client";

import { FilePenLine } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { AttendanceDay, Regularisation } from "@/lib/api/types";
import { canRegularise, formatClock, formatDuration, statusOf } from "@/lib/time/attendance";
import { formatDayLong } from "@/lib/time/calendar";

import { StatusMark } from "./status-mark";

interface DayDetailProps {
  day: AttendanceDay | null;
  today: string;
  timeZone: string;
  /** A correction of this day still waiting for a decision. */
  pending: Regularisation | null;
  onCorrect: (day: AttendanceDay) => void;
}

/** The day picked in the heatmap, in words, with a way to ask for a correction. */
export function DayDetail({ day, today, timeZone, pending, onCorrect }: DayDetailProps) {
  if (day === null) {
    return <p className="text-md text-fg-muted">Pick a day to see its details.</p>;
  }
  const times = day.check_in
    ? `${formatClock(day.check_in, timeZone)} to ${day.check_out ? formatClock(day.check_out, timeZone) : "now"}`
    : null;

  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex flex-col gap-1.5">
        <p className="text-base font-medium text-fg">{formatDayLong(day.date)}</p>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <StatusMark status={statusOf(day)} />
          {day.holiday && <span className="text-md text-fg-muted">{day.holiday}</span>}
          {times && <span className="font-mono text-md text-fg-muted tabular-nums">{times}</span>}
          {typeof day.minutes === "number" && day.minutes > 0 && <span className="text-md text-fg-muted">{formatDuration(day.minutes)}</span>}
        </div>
        {day.note && <p className="text-sm text-fg-muted">{day.note}</p>}
      </div>
      {pending ? (
        <Badge tone="warning">Correction waiting for approval</Badge>
      ) : (
        canRegularise(day, today) && (
          <Button type="button" variant="secondary" onClick={() => onCorrect(day)}>
            <FilePenLine aria-hidden />
            Request a correction
          </Button>
        )
      )}
    </div>
  );
}
