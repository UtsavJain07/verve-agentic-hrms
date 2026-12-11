"use client";

import type { ReactNode } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { TileHeatmap, type HeatmapTile } from "@/components/verve/tile-heatmap";
import { Tile } from "@/components/verve/tile";
import type { AttendanceDay, AttendanceMonth } from "@/lib/api/types";
import { LEGEND_ORDER, STATUS_LOOK, formatDuration, statusOf } from "@/lib/time/attendance";
import { formatDayLong, formatMonth } from "@/lib/time/calendar";

import { StatusMark } from "./status-mark";

interface MonthHeatmapProps {
  /** The first day of the month on show. */
  month: string;
  data: AttendanceMonth | null;
  error: unknown;
  onRetry: () => void;
  today: string;
  selected: string | null;
  onSelect: (date: string) => void;
  canGoBack: boolean;
  canGoForward: boolean;
  onMonthChange: (step: -1 | 1) => void;
  /** The selected day's details, under the grid. */
  children: ReactNode;
}

/** A day's tile: its colour and mark, and the whole day in words for screen readers. */
function tileFor(day: AttendanceDay): HeatmapTile {
  const status = statusOf(day);
  const look = STATUS_LOOK[status];
  const parts = [formatDayLong(day.date), look.label];
  if (day.holiday) {
    parts.push(day.holiday);
  }
  if (typeof day.minutes === "number" && day.minutes > 0) {
    parts.push(`worked ${formatDuration(day.minutes)}`);
  }
  return { date: day.date, className: look.tile, mark: look.mark, label: parts.join(", ") };
}

/** The month as tiles coloured by status, with the month's totals, a legend and the selected day underneath. */
export function MonthHeatmap({ month, data, error, onRetry, today, selected, onSelect, canGoBack, canGoForward, onMonthChange, children }: MonthHeatmapProps) {
  const monthName = formatMonth(month);
  return (
    <Tile tilt={false} className="h-full">
      <section aria-labelledby="month-heading" className="flex flex-col gap-5">
        <div className="flex items-center justify-between gap-3">
          <h2 id="month-heading" className="text-xl text-fg" aria-live="polite">
            {monthName}
          </h2>
          <div className="flex gap-1">
            <Button type="button" variant="ghost" size="icon" aria-label="Previous month" disabled={!canGoBack} onClick={() => onMonthChange(-1)}>
              <ChevronLeft aria-hidden />
            </Button>
            <Button type="button" variant="ghost" size="icon" aria-label="Next month" disabled={!canGoForward} onClick={() => onMonthChange(1)}>
              <ChevronRight aria-hidden />
            </Button>
          </div>
        </div>

        {error ? (
          <InlineProblem error={error} onRetry={onRetry} />
        ) : data === null ? (
          <Skeleton className="aspect-[7/5.6] w-full rounded-tile" />
        ) : (
          <TileHeatmap
            month={month}
            tiles={data.days.map(tileFor)}
            label={`Attendance in ${monthName}`}
            selected={selected}
            today={today}
            onSelect={onSelect}
          />
        )}

        <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-2">
          {LEGEND_ORDER.map((status) => (
            <li key={status} className="flex items-center gap-1.5">
              <StatusMark status={status} className="text-sm" />
              {data && status !== "weekend" && <span className="text-sm text-fg-muted tabular-nums">{data.totals[status] ?? 0}</span>}
            </li>
          ))}
        </ul>

        <div className="border-t border-grout pt-4">{children}</div>
      </section>
    </Tile>
  );
}
