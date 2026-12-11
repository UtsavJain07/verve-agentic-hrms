"use client";

import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { WEEKDAYS, dayOfMonth, monthWeeks, weekdayIndex } from "@/lib/time/calendar";
import { moveInMonth } from "@/lib/time/grid-navigation";
import { cn } from "@/lib/utils";

export interface HeatmapTile {
  date: string;
  /** Classes that colour the tile. */
  className: string;
  /** The small mark in the tile's corner, so the status never rests on colour alone. */
  mark: string;
  /** Everything about the day in words, for screen readers. */
  label: string;
  /** Greyed and not selectable, such as weekends in a leave picker. It stays focusable, so arrows never skip it. */
  disabled?: boolean;
  /** Part of a picked range. Without it, only the `selected` day counts as picked. */
  selected?: boolean;
}

interface TileHeatmapProps {
  /** Any date of the month to show. */
  month: string;
  /** One tile per day of the month, in order. */
  tiles: readonly HeatmapTile[];
  /** The grid's name, such as "Attendance in December 2026". */
  label: string;
  selected: string | null;
  today: string;
  onSelect: (date: string) => void;
  /** Extra content inside a tile, under the day number. */
  renderExtra?: (tile: HeatmapTile) => ReactNode;
}

/**
 * A month as a grid of tiles, one per day. It follows the grid pattern for
 * keyboards: Tab enters it once, on the selected day (or today); arrows move
 * a day or a week; Home and End jump to the ends of the week; Enter or Space
 * picks the day.
 */
export function TileHeatmap({ month, tiles, label, selected, today, onSelect, renderExtra }: TileHeatmapProps) {
  const weeks = monthWeeks(month);
  const byDate = new Map(tiles.map((tile) => [tile.date, tile]));
  const firstWeekday = weekdayIndex(tiles[0]?.date ?? month);
  const fallback = byDate.has(today) ? today : (tiles[0]?.date ?? null);
  const [focused, setFocused] = useState<string | null>(null);
  // The roving focus: the one day the Tab key lands on.
  const current = focused !== null && byDate.has(focused) ? focused : selected !== null && byDate.has(selected) ? selected : fallback;
  const buttons = useRef(new Map<string, HTMLButtonElement>());

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>, date: string) {
    const next = moveInMonth(dayOfMonth(date) - 1, event.key, tiles.length, firstWeekday);
    if (next === null) {
      return;
    }
    event.preventDefault();
    const target = tiles[next]?.date;
    if (target) {
      setFocused(target);
      buttons.current.get(target)?.focus();
    }
  }

  return (
    <div role="grid" aria-label={label} className="flex flex-col gap-1.5">
      <div role="row" className="grid grid-cols-7 gap-1.5">
        {WEEKDAYS.map((weekday) => (
          <div key={weekday.short} role="columnheader" aria-label={weekday.long} className="text-center text-xs font-medium text-fg-muted">
            {weekday.short}
          </div>
        ))}
      </div>
      {weeks.map((week, row) => (
        <div key={row} role="row" className="grid grid-cols-7 gap-1.5">
          {week.map((date, column) => {
            const tile = date === null ? undefined : byDate.get(date);
            if (date === null || tile === undefined) {
              return <div key={`empty-${column}`} role="gridcell" />;
            }
            const inRange = tile.selected !== undefined;
            const isSelected = tile.selected ?? date === selected;
            return (
              <div key={date} role="gridcell" aria-selected={isSelected}>
                <button
                  ref={(element) => {
                    if (element) {
                      buttons.current.set(date, element);
                    } else {
                      buttons.current.delete(date);
                    }
                  }}
                  type="button"
                  tabIndex={date === current ? 0 : -1}
                  aria-label={tile.label}
                  aria-current={date === today ? "date" : undefined}
                  aria-disabled={tile.disabled || undefined}
                  data-date={date}
                  onClick={() => {
                    setFocused(date);
                    if (!tile.disabled) {
                      onSelect(date);
                    }
                  }}
                  onKeyDown={(event) => handleKeyDown(event, date)}
                  className={cn(
                    "relative flex aspect-square min-h-11 w-full cursor-pointer flex-col justify-between rounded-tile border p-1.5 text-left transition-transform duration-hover ease-snappy hover:-translate-y-px motion-reduce:transition-none motion-reduce:hover:translate-y-0 sm:p-2",
                    "aria-disabled:cursor-default aria-disabled:opacity-55 aria-disabled:hover:translate-y-0",
                    tile.className,
                    !inRange && isSelected && "ring-2 ring-fg ring-offset-2 ring-offset-surface-1",
                    date === today && !isSelected && "outline-2 outline-offset-2 outline-terracotta outline-dashed",
                  )}
                >
                  <span className="text-sm leading-none font-medium text-fg tabular-nums">{dayOfMonth(date)}</span>
                  <span aria-hidden className="self-end text-xs leading-none font-semibold text-fg">
                    {tile.mark}
                  </span>
                  {renderExtra?.(tile)}
                </button>
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}
