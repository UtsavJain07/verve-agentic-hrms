import { describe, expect, it } from "vitest";

import { leaveOnDay, leaveText } from "@/lib/recruiting/interviews";

import { absence, panelist } from "../../support/interviews";

const PRIYA = panelist("Priya Nair").id;
const ARJUN = panelist("Arjun Mehta").id;

describe("the panel's leave on the interview's day", () => {
  it("marks a whole day away, which overlaps any slot", () => {
    const leave = leaveOnDay([absence("Priya Nair", "2026-12-11", "2026-12-15")], "2026-12-14", "10:30", 60);
    expect(leave.get(PRIYA)).toEqual({ part: "day", pending: false, clashes: true });
    expect(leave.has(ARJUN)).toBe(false);
  });

  it("ignores time away on other days", () => {
    expect(leaveOnDay([absence("Priya Nair", "2026-12-15", "2026-12-16")], "2026-12-14", "10:30", 60).size).toBe(0);
    expect(leaveOnDay([absence("Priya Nair", "2026-12-10", "2026-12-11")], "2026-12-14", "10:30", 60).size).toBe(0);
  });

  it("reads a half day at the start as the first afternoon only", () => {
    const away = [absence("Priya Nair", "2026-12-14", "2026-12-15", { half_day_start: true })];
    expect(leaveOnDay(away, "2026-12-14", "14:00", 60).get(PRIYA)).toEqual({ part: "afternoon", pending: false, clashes: true });
    expect(leaveOnDay(away, "2026-12-15", "14:00", 60).get(PRIYA)?.part).toBe("day");
  });

  it("reads a half day at the end as the last morning only", () => {
    const away = [absence("Priya Nair", "2026-12-11", "2026-12-14", { half_day_end: true })];
    expect(leaveOnDay(away, "2026-12-14", "10:30", 60).get(PRIYA)).toEqual({ part: "morning", pending: false, clashes: true });
    expect(leaveOnDay(away, "2026-12-11", "10:30", 60).get(PRIYA)?.part).toBe("day");
  });

  it("reads a single half day the same way", () => {
    expect(leaveOnDay([absence("Priya Nair", "2026-12-14", "2026-12-14", { half_day_start: true })], "2026-12-14", "10:00", 30).get(PRIYA)?.part).toBe(
      "afternoon",
    );
    expect(leaveOnDay([absence("Priya Nair", "2026-12-14", "2026-12-14", { half_day_end: true })], "2026-12-14", "10:00", 30).get(PRIYA)?.part).toBe("morning");
  });

  it("splits the day at 13:00 to tell whether a half day overlaps the slot", () => {
    const morning = [absence("Priya Nair", "2026-12-14", "2026-12-14", { half_day_end: true })];
    expect(leaveOnDay(morning, "2026-12-14", "12:30", 60).get(PRIYA)?.clashes).toBe(true);
    expect(leaveOnDay(morning, "2026-12-14", "13:00", 60).get(PRIYA)?.clashes).toBe(false);

    const afternoon = [absence("Priya Nair", "2026-12-14", "2026-12-14", { half_day_start: true })];
    expect(leaveOnDay(afternoon, "2026-12-14", "12:00", 60).get(PRIYA)?.clashes).toBe(false);
    expect(leaveOnDay(afternoon, "2026-12-14", "12:30", 60).get(PRIYA)?.clashes).toBe(true);
    expect(leaveOnDay(afternoon, "2026-12-14", "09:00", 30).get(PRIYA)?.clashes).toBe(false);
  });

  it("marks leave that is not approved yet", () => {
    const leave = leaveOnDay([absence("Arjun Mehta", "2026-12-14", "2026-12-14", { status: "pending" })], "2026-12-14", "10:30", 60);
    expect(leave.get(ARJUN)).toEqual({ part: "day", pending: true, clashes: true });
  });

  it("adds up several requests on one day", () => {
    const away = [
      absence("Priya Nair", "2026-12-14", "2026-12-14", { half_day_end: true, status: "pending" }),
      absence("Priya Nair", "2026-12-14", "2026-12-15", { half_day_start: true }),
    ];
    expect(leaveOnDay(away, "2026-12-14", "16:00", 30).get(PRIYA)).toEqual({ part: "day", pending: false, clashes: true });
  });

  it("shows leave without a clash while the start time is not chosen", () => {
    expect(leaveOnDay([absence("Priya Nair", "2026-12-14")], "2026-12-14", "", 60).get(PRIYA)).toEqual({ part: "day", pending: false, clashes: false });
  });

  it("says it in words", () => {
    expect(leaveText({ part: "day", pending: false, clashes: true })).toBe("On leave all day. Overlaps this interview.");
    expect(leaveText({ part: "morning", pending: true, clashes: true })).toBe("On leave in the morning, not approved yet. Overlaps this interview.");
    expect(leaveText({ part: "afternoon", pending: false, clashes: false })).toBe("On leave in the afternoon.");
    expect(leaveText({ part: "afternoon", pending: true, clashes: false })).toBe("On leave in the afternoon, not approved yet.");
  });
});
