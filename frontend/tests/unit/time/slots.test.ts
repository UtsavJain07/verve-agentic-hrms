import { describe, expect, it } from "vitest";

import { halfOfHour, leaveActionFor, slot, slotDay, slotRange, workingSlots, type LeaveSpan } from "@/lib/time/slots";

const NO_HOLIDAYS: ReadonlySet<string> = new Set();

function span(start: string, end: string, startHalf: "first" | "second" = "first", endHalf: "first" | "second" = "second"): LeaveSpan {
  return { start_date: start, start_half: startHalf, end_date: end, end_half: endHalf };
}

describe("half-day slots", () => {
  it("counts two slots a day from 1 January 2000", () => {
    expect(slot("2000-01-01", "first")).toBe(0);
    expect(slot("2000-01-01", "second")).toBe(1);
    expect(slot("2000-01-02", "first")).toBe(2);
  });

  it("turns a slot back into its date and half", () => {
    const number = slot("2026-12-10", "second");
    expect(slotDay(number)).toEqual({ date: "2026-12-10", half: "second" });
    expect(slotDay(number + 1)).toEqual({ date: "2026-12-11", half: "first" });
  });

  it("splits the day at 13:00", () => {
    expect(halfOfHour(9)).toBe("first");
    expect(halfOfHour(12)).toBe("first");
    expect(halfOfHour(13)).toBe("second");
  });

  it("takes a half-open range of slots, or none when it ends before it starts", () => {
    const first = slot("2026-12-10", "first");
    expect(slotRange(span("2026-12-10", "2026-12-11"))).toEqual([first, first + 4]);
    expect(slotRange(span("2026-12-10", "2026-12-10", "second", "second"))).toEqual([first + 1, first + 2]);
    expect(slotRange(span("2026-12-11", "2026-12-10"))).toBeNull();
  });

  it("leaves weekends and holidays out of working slots", () => {
    // Friday 11 to Tuesday 15 December, with the Monday a holiday: only Friday and Tuesday count.
    const slots = workingSlots(span("2026-12-11", "2026-12-15", "second", "first"), new Set(["2026-12-14"]));
    expect(slots).toEqual([slot("2026-12-11", "second"), slot("2026-12-15", "first")]);
  });
});

describe("leaveActionFor", () => {
  const thuFri = { ...span("2026-12-10", "2026-12-11"), status: "approved" };

  it("lets a waiting request be cancelled", () => {
    expect(leaveActionFor({ ...thuFri, status: "pending" }, slot("2026-12-11", "second"), NO_HOLIDAYS)).toBe("cancel");
  });

  it("offers nothing on declined or cancelled requests", () => {
    expect(leaveActionFor({ ...thuFri, status: "rejected" }, 0, NO_HOLIDAYS)).toBeNull();
    expect(leaveActionFor({ ...thuFri, status: "cancelled" }, 0, NO_HOLIDAYS)).toBeNull();
  });

  it("lets approved leave be cancelled until its first working half-day", () => {
    expect(leaveActionFor(thuFri, slot("2026-12-09", "second"), NO_HOLIDAYS)).toBe("cancel");
  });

  it("counts leave that starts on a weekend as started only on its first working half-day", () => {
    const fromSaturday = { ...span("2026-12-12", "2026-12-15"), status: "approved" };
    expect(leaveActionFor(fromSaturday, slot("2026-12-13", "second"), NO_HOLIDAYS)).toBe("cancel");
    expect(leaveActionFor(fromSaturday, slot("2026-12-14", "first"), NO_HOLIDAYS)).toBe("withdraw");
  });

  it("lets the rest be withdrawn once it has started", () => {
    expect(leaveActionFor(thuFri, slot("2026-12-10", "second"), NO_HOLIDAYS)).toBe("withdraw");
  });

  it("offers nothing on the last half-day, or when only days off are left", () => {
    expect(leaveActionFor(thuFri, slot("2026-12-11", "second"), NO_HOLIDAYS)).toBeNull();
    const intoWeekend = { ...span("2026-12-11", "2026-12-13"), status: "approved" };
    expect(leaveActionFor(intoWeekend, slot("2026-12-11", "second"), NO_HOLIDAYS)).toBeNull();
  });
});
