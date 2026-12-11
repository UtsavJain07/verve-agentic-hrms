import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TileHeatmap, type HeatmapTile } from "@/components/verve/tile-heatmap";
import { datesBetween, formatDayLong, isWeekend } from "@/lib/time/calendar";

// December 2026 starts on a Tuesday; the 10th is "today".
const DECEMBER = datesBetween("2026-12-01", "2026-12-31");

function tiles(): HeatmapTile[] {
  return DECEMBER.map((date) => ({
    date,
    className: "",
    mark: isWeekend(date) ? "·" : "P",
    label: `${formatDayLong(date)}, ${isWeekend(date) ? "weekend" : "present"}`,
    disabled: isWeekend(date),
  }));
}

function renderMonth(selected: string | null = null) {
  const onSelect = vi.fn();
  render(<TileHeatmap month="2026-12-01" tiles={tiles()} label="Attendance in December 2026" selected={selected} today="2026-12-10" onSelect={onSelect} />);
  const grid = screen.getByRole("grid", { name: "Attendance in December 2026" });
  const day = (date: string) => within(grid).getByRole("button", { name: new RegExp(`^${formatDayLong(date)}`) });
  return { grid, day, onSelect };
}

describe("TileHeatmap", () => {
  it("lays the month out under Monday-to-Sunday headers, every day named in words", () => {
    const { grid, day } = renderMonth();
    expect(within(grid).getAllByRole("columnheader").map((header) => header.getAttribute("aria-label"))).toEqual([
      "Monday",
      "Tuesday",
      "Wednesday",
      "Thursday",
      "Friday",
      "Saturday",
      "Sunday",
    ]);
    expect(within(grid).getAllByRole("button")).toHaveLength(31);
    expect(day("2026-12-10").getAttribute("aria-label")).toBe("Thursday 10 December 2026, present");
    expect(day("2026-12-10").getAttribute("aria-current")).toBe("date");
  });

  it("lets Tab land on one day only: today, when nothing is selected", () => {
    const { grid, day } = renderMonth();
    const reachable = within(grid)
      .getAllByRole("button")
      .filter((button) => button.tabIndex === 0);
    expect(reachable).toEqual([day("2026-12-10")]);
  });

  it("lets Tab land on the selected day when there is one", () => {
    const { day } = renderMonth("2026-12-03");
    expect(day("2026-12-03").tabIndex).toBe(0);
    expect(day("2026-12-10").tabIndex).toBe(-1);
  });

  it("moves the focus with the arrow keys, Home and End", () => {
    const { day } = renderMonth();
    day("2026-12-10").focus();

    fireEvent.keyDown(day("2026-12-10"), { key: "ArrowRight" });
    expect(document.activeElement).toBe(day("2026-12-11"));
    fireEvent.keyDown(day("2026-12-11"), { key: "ArrowDown" });
    expect(document.activeElement).toBe(day("2026-12-18"));
    fireEvent.keyDown(day("2026-12-18"), { key: "Home" });
    expect(document.activeElement).toBe(day("2026-12-14"));
    fireEvent.keyDown(day("2026-12-14"), { key: "End" });
    expect(document.activeElement).toBe(day("2026-12-20"));
    // The focus moved, so Tab now lands on the day it moved to.
    expect(day("2026-12-20").tabIndex).toBe(0);
    expect(day("2026-12-10").tabIndex).toBe(-1);
  });

  it("picks a day on click, and keeps greyed days focusable but not pickable", () => {
    const { day, onSelect } = renderMonth();
    fireEvent.click(day("2026-12-11"));
    expect(onSelect).toHaveBeenCalledWith("2026-12-11");

    fireEvent.click(day("2026-12-12"));
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(day("2026-12-12").getAttribute("aria-disabled")).toBe("true");
  });

  it("marks the selected day as selected", () => {
    const { day } = renderMonth("2026-12-03");
    expect(day("2026-12-03").parentElement?.getAttribute("aria-selected")).toBe("true");
    expect(day("2026-12-04").parentElement?.getAttribute("aria-selected")).toBe("false");
  });
});
