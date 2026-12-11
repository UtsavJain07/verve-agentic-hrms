import { describe, expect, it } from "vitest";

import {
  addDays,
  addMonths,
  datesBetween,
  formatDayLong,
  formatDayShort,
  formatMonth,
  isIsoDate,
  isWeekend,
  monthEnd,
  monthStart,
  monthWeeks,
  parseMonthKey,
  wallClock,
  weekdayIndex,
} from "@/lib/time/calendar";
import { moveInMonth } from "@/lib/time/grid-navigation";

// 10 December 2026, a Thursday, is the day the seeded data is anchored to.
const TODAY = "2026-12-10";

describe("calendar arithmetic", () => {
  it("adds days across months and years", () => {
    expect(addDays(TODAY, 1)).toBe("2026-12-11");
    expect(addDays(TODAY, 22)).toBe("2027-01-01");
    expect(addDays("2027-03-01", -1)).toBe("2027-02-28");
  });

  it("counts weekdays from Monday and knows the weekend", () => {
    expect(weekdayIndex(TODAY)).toBe(3);
    expect(weekdayIndex("2026-12-14")).toBe(0);
    expect(isWeekend("2026-12-12")).toBe(true);
    expect(isWeekend("2026-12-13")).toBe(true);
    expect(isWeekend("2026-12-14")).toBe(false);
  });

  it("lists the dates of a range, both ends included", () => {
    expect(datesBetween("2026-12-30", "2027-01-02")).toEqual(["2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02"]);
    expect(datesBetween(TODAY, TODAY)).toEqual([TODAY]);
    expect(datesBetween("2026-12-11", TODAY)).toEqual([]);
  });

  it("finds the ends of months, leap years included", () => {
    expect(monthStart(TODAY)).toBe("2026-12-01");
    expect(monthEnd(TODAY)).toBe("2026-12-31");
    expect(monthEnd("2028-02-10")).toBe("2028-02-29");
    expect(addMonths(TODAY, 1)).toBe("2027-01-01");
    expect(addMonths(TODAY, -12)).toBe("2025-12-01");
  });

  it("accepts only real dates and month keys from an address", () => {
    expect(isIsoDate("2026-12-10")).toBe(true);
    expect(isIsoDate("2026-02-30")).toBe(false);
    expect(isIsoDate("10/12/2026")).toBe(false);
    expect(isIsoDate(undefined)).toBe(false);
    expect(parseMonthKey("2026-12")).toBe("2026-12-01");
    expect(parseMonthKey("2026-13")).toBeNull();
    expect(parseMonthKey("")).toBeNull();
  });

  it("lays a month out in weeks from Monday, with empty places around it", () => {
    const weeks = monthWeeks(TODAY);
    // 1 December 2026 is a Tuesday, so the first week starts with one empty place.
    expect(weeks[0]).toEqual([null, "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06"]);
    expect(weeks).toHaveLength(5);
    expect(weeks.at(-1)).toEqual(["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", null, null, null]);
  });

  it("names days and months as people read them", () => {
    expect(formatMonth(TODAY)).toBe("December 2026");
    expect(formatDayLong(TODAY)).toBe("Thursday 10 December 2026");
    expect(formatDayShort(TODAY)).toBe("Thu 10 Dec");
  });

  it("reads the office's wall clock, whatever the browser's time zone", () => {
    expect(wallClock("2026-12-10T04:30:05Z", "Asia/Kolkata")).toEqual({ date: TODAY, hour: 10, minute: 0 });
    // Late evening in UTC is already the next day in India.
    expect(wallClock("2026-12-10T20:00:00Z", "Asia/Kolkata")).toEqual({ date: "2026-12-11", hour: 1, minute: 30 });
  });
});

describe("moveInMonth", () => {
  // December 2026: 31 days, and the 1st is a Tuesday (column 1).
  const move = (day: number, key: string) => moveInMonth(day, key, 31, 1);

  it("moves a day sideways and a week up or down", () => {
    expect(move(0, "ArrowRight")).toBe(1);
    expect(move(9, "ArrowLeft")).toBe(8);
    expect(move(0, "ArrowDown")).toBe(7);
    expect(move(9, "ArrowUp")).toBe(2);
  });

  it("never leaves the month", () => {
    expect(move(0, "ArrowLeft")).toBe(0);
    expect(move(30, "ArrowRight")).toBe(30);
    expect(move(3, "ArrowUp")).toBe(3);
    expect(move(28, "ArrowDown")).toBe(28);
  });

  it("goes to the start and end of the week with Home and End", () => {
    // The 3rd (day 2) is a Thursday: Monday the 30th is in November, so Home stops at the 1st.
    expect(move(2, "Home")).toBe(0);
    expect(move(0, "End")).toBe(5);
    // The 10th (day 9) is a Thursday: Monday the 7th and Sunday the 13th.
    expect(move(9, "Home")).toBe(6);
    expect(move(9, "End")).toBe(12);
    expect(move(29, "End")).toBe(30);
  });

  it("ignores other keys", () => {
    expect(move(4, "Enter")).toBeNull();
    expect(move(4, "a")).toBeNull();
  });
});
