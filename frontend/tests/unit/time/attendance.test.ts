import { describe, expect, it } from "vitest";

import { canRegularise, formatClock, formatDuration, isClockedIn, statusOf, validateRegularisation, workedMinutes } from "@/lib/time/attendance";

const NOW = Date.parse("2026-12-10T08:30:00Z");

describe("worked time", () => {
  it("is nothing before clocking in", () => {
    expect(workedMinutes(null, NOW)).toBe(0);
    expect(workedMinutes({ check_in: null, check_out: null, minutes: null }, NOW)).toBe(0);
  });

  it("runs on while clocked in, and is the recorded total after", () => {
    expect(workedMinutes({ check_in: "2026-12-10T03:42:00Z", check_out: null, minutes: null }, NOW)).toBe(288);
    expect(workedMinutes({ check_in: "2026-12-10T03:42:00Z", check_out: "2026-12-10T04:00:00Z", minutes: null }, NOW)).toBe(18);
    expect(workedMinutes({ check_in: "2026-12-10T03:42:00Z", check_out: "2026-12-10T12:00:00Z", minutes: 470 }, NOW)).toBe(470);
  });

  it("reads as hours and minutes", () => {
    expect(formatDuration(45)).toBe("45 min");
    expect(formatDuration(480)).toBe("8 h");
    expect(formatDuration(425)).toBe("7 h 5 min");
  });

  it("shows clock times in the office's time zone", () => {
    expect(formatClock("2026-12-10T03:42:00Z", "Asia/Kolkata")).toBe("09:12");
  });

  it("knows when someone is clocked in", () => {
    expect(isClockedIn({ check_in: "2026-12-10T03:42:00Z", check_out: null })).toBe(true);
    expect(isClockedIn({ check_in: "2026-12-10T03:42:00Z", check_out: "2026-12-10T12:00:00Z" })).toBe(false);
    expect(isClockedIn(null)).toBe(false);
  });

  it("treats a day without a status as having no record yet", () => {
    expect(statusOf({ status: null })).toBe("none");
    expect(statusOf({ status: "wfh" })).toBe("wfh");
  });
});

describe("corrections", () => {
  const today = "2026-12-10";

  it("are possible on past working days within 60 days", () => {
    expect(canRegularise({ date: "2026-12-09", status: "absent" }, today)).toBe(true);
    expect(canRegularise({ date: today, status: "needs_regularisation" }, today)).toBe(true);
    expect(canRegularise({ date: "2026-10-11", status: "present" }, today)).toBe(true);
    expect(canRegularise({ date: "2026-10-10", status: "present" }, today)).toBe(false);
  });

  it("are not possible on future days, weekends, holidays or leave", () => {
    expect(canRegularise({ date: "2026-12-11", status: null }, today)).toBe(false);
    expect(canRegularise({ date: "2026-12-06", status: "weekend" }, today)).toBe(false);
    expect(canRegularise({ date: "2026-12-08", status: "holiday" }, today)).toBe(false);
    expect(canRegularise({ date: "2026-12-07", status: "on_leave" }, today)).toBe(false);
  });

  it("check the times and the reason the way the API does", () => {
    expect(validateRegularisation({ checkIn: "09:30", checkOut: "18:00", reason: "Forgot to clock out" })).toEqual({});
    expect(validateRegularisation({ checkIn: "9:30", checkOut: "25:00", reason: "ok" })).toEqual({
      checkIn: "Enter the time you clocked in, such as 09:30.",
      checkOut: "Enter the time you clocked out, such as 18:00.",
      reason: "Say in a few words why the record is wrong.",
    });
    expect(validateRegularisation({ checkIn: "18:00", checkOut: "09:30", reason: "Wrong way round" }).checkOut).toBe(
      "Clocking out must come after clocking in.",
    );
    expect(validateRegularisation({ checkIn: "09:30", checkOut: "18:00", reason: "x".repeat(501) }).reason).toBe(
      "Keep the reason under 500 characters.",
    );
  });
});
