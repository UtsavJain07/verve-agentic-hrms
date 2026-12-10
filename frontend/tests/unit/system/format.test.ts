import { describe, expect, it } from "vitest";

import { formatCalendarDate, formatClockTime, formatLatency } from "@/lib/system/format";

describe("formatCalendarDate", () => {
  it("spells out a calendar date without shifting it by a time zone", () => {
    expect(formatCalendarDate("2026-12-10")).toBe("Thursday, 10 December 2026");
  });

  it("returns anything unparseable as it came", () => {
    expect(formatCalendarDate("soon")).toBe("soon");
  });
});

describe("formatClockTime", () => {
  it("shows the time in the given zone", () => {
    expect(formatClockTime("2026-12-10T04:30:05Z", "Asia/Kolkata")).toBe("10:00:05 am");
  });

  it("accepts epoch milliseconds", () => {
    expect(formatClockTime(Date.UTC(2026, 11, 10, 4, 30, 5), "UTC")).toBe("4:30:05 am");
  });

  it("falls back to the local zone for an unknown zone name", () => {
    expect(formatClockTime("2026-12-10T04:30:05Z", "Mars/Olympus")).toMatch(/^\d{1,2}:\d{2}:\d{2}\s?(am|pm)$/);
  });

  it("returns an invalid timestamp as it came", () => {
    expect(formatClockTime("not a time")).toBe("not a time");
  });
});

describe("formatLatency", () => {
  it("keeps one decimal only for small values", () => {
    expect(formatLatency(1.84)).toBe("1.8 ms");
    expect(formatLatency(23.4)).toBe("23 ms");
  });
});
