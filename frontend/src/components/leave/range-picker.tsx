"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";
import { TileHeatmap, type HeatmapTile } from "@/components/verve/tile-heatmap";
import type { Holiday } from "@/lib/api/types";
import { datesBetween, formatDayLong, formatMonth, isWeekend, monthEnd } from "@/lib/time/calendar";
import { inPickedRange, type ApplyForm } from "@/lib/time/leave";

interface RangePickerProps {
  /** The first day of the month on show. */
  month: string;
  canGoBack: boolean;
  canGoForward: boolean;
  onMonthChange: (step: -1 | 1) => void;
  form: Pick<ApplyForm, "start" | "end">;
  holidays: ReadonlyMap<string, Holiday>;
  today: string;
  onPick: (date: string) => void;
}

/** A day as the picker shows it: weekends and holidays greyed, the picked range lit. */
function tileFor(date: string, form: Pick<ApplyForm, "start" | "end">, holidays: ReadonlyMap<string, Holiday>): HeatmapTile {
  const holiday = holidays.get(date);
  const dayOff = isWeekend(date) || (holiday !== undefined && !holiday.optional);
  const picked = inPickedRange(form, date);
  const endpoint = date === form.start || date === (form.end ?? form.start);
  const parts = [formatDayLong(date)];
  if (isWeekend(date)) {
    parts.push("weekend");
  } else if (holiday) {
    parts.push(`${holiday.optional ? "optional holiday" : "holiday"}: ${holiday.name}`);
  }
  let className = "bg-surface-1 border-grout-strong";
  if (dayOff) {
    className = "bg-surface-3 border-grout";
  } else if (picked) {
    className = endpoint ? "bg-terracotta/40 border-terracotta" : "bg-terracotta/20 border-terracotta/60";
  }
  return {
    date,
    className,
    mark: isWeekend(date) ? "" : holiday ? (holiday.optional ? "☆" : "★") : "",
    label: parts.join(", "),
    // Days off cannot start or end a range; inside one they are simply skipped.
    disabled: dayOff,
    selected: picked,
  };
}

/**
 * The calendar of the apply drawer: pick the first day, then the last.
 * Weekends and the office's holidays are greyed and cannot be picked, since
 * leave never counts them; optional holidays are working days, marked ☆.
 */
export function RangePicker({ month, canGoBack, canGoForward, onMonthChange, form, holidays, today, onPick }: RangePickerProps) {
  const monthName = formatMonth(month);
  const tiles = datesBetween(month, monthEnd(month)).map((date) => tileFor(date, form, holidays));
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <p className="text-base font-medium text-fg" aria-live="polite">
          {monthName}
        </p>
        <div className="flex gap-1">
          <Button type="button" variant="ghost" size="icon" aria-label="Previous month" disabled={!canGoBack} onClick={() => onMonthChange(-1)}>
            <ChevronLeft aria-hidden />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Next month" disabled={!canGoForward} onClick={() => onMonthChange(1)}>
            <ChevronRight aria-hidden />
          </Button>
        </div>
      </div>
      <TileHeatmap month={month} tiles={tiles} label={`Pick dates in ${monthName}`} selected={form.start} today={today} onSelect={onPick} />
    </div>
  );
}
