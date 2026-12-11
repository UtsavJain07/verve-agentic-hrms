import { describe, expect, it } from "vitest";

import {
  applyFormReducer,
  emptyApplyForm,
  formatDayCount,
  formatDays,
  formatSpan,
  inPickedRange,
  reasonProblem,
  splitFlags,
  toLeaveRange,
  type ApplyAction,
  type ApplyForm,
} from "@/lib/time/leave";

function run(...actions: ApplyAction[]): ApplyForm {
  return actions.reduce(applyFormReducer, emptyApplyForm("cl"));
}

const pick = (date: string): ApplyAction => ({ type: "pickDate", date });

describe("leave in words", () => {
  it("counts days the way people say them", () => {
    expect(formatDays("1.00")).toBe("1 day");
    expect(formatDays("2.50")).toBe("2.5 days");
    expect(formatDays(0.5)).toBe("0.5 days");
    expect(formatDayCount("8.00")).toBe("8");
    expect(formatDayCount("1.5")).toBe("1.5");
  });

  it("names a span with its halves", () => {
    expect(formatSpan({ start_date: "2026-12-11", end_date: "2026-12-14", start_half: "first", end_half: "second" })).toBe("Fri 11 Dec to Mon 14 Dec");
    expect(formatSpan({ start_date: "2026-12-11", end_date: "2026-12-14", start_half: "second", end_half: "first" })).toBe(
      "Fri 11 Dec (afternoon) to Mon 14 Dec (morning)",
    );
    expect(formatSpan({ start_date: "2026-12-11", end_date: "2026-12-11", start_half: "first", end_half: "second" })).toBe("Fri 11 Dec");
    expect(formatSpan({ start_date: "2026-12-11", end_date: "2026-12-11", start_half: "first", end_half: "first" })).toBe("Fri 11 Dec (morning)");
  });

  it("puts the flags that stop a request before the warnings", () => {
    expect(splitFlags(["document_needed", "overlaps_own", "starts_in_past", "insufficient_balance"])).toEqual({
      blocking: ["overlaps_own", "insufficient_balance"],
      warnings: ["document_needed", "starts_in_past"],
    });
  });

  it("asks for a reason of sensible length", () => {
    expect(reasonProblem("  ")).toBe("Add a short reason for your approver.");
    expect(reasonProblem("Family visit")).toBeNull();
    expect(reasonProblem("x".repeat(501))).toBe("Keep the reason under 500 characters.");
  });
});

describe("the apply form", () => {
  it("starts a range with the first pick and ends it with the second", () => {
    const form = run(pick("2026-12-14"), pick("2026-12-16"));
    expect(form).toMatchObject({ start: "2026-12-14", end: "2026-12-16" });
    expect(inPickedRange(form, "2026-12-15")).toBe(true);
    expect(inPickedRange(form, "2026-12-17")).toBe(false);
  });

  it("starts over when the second pick comes first, or after a finished range", () => {
    expect(run(pick("2026-12-14"), pick("2026-12-11"))).toMatchObject({ start: "2026-12-11", end: null });
    expect(run(pick("2026-12-14"), pick("2026-12-16"), pick("2026-12-21"))).toMatchObject({ start: "2026-12-21", end: null });
  });

  it("keeps a one-day request when its day is picked again", () => {
    expect(run(pick("2026-12-14"), pick("2026-12-14"))).toMatchObject({ start: "2026-12-14", end: null });
  });

  it("forgets the halves when the dates change", () => {
    const form = run(pick("2026-12-14"), { type: "setDayPart", dayPart: "second" }, pick("2026-12-10"));
    expect(form.dayPart).toBe("full");
    const cleared = run(pick("2026-12-14"), pick("2026-12-15"), { type: "setEndMorning", value: true }, { type: "clearDates" });
    expect(cleared).toMatchObject({ start: null, end: null, endMorning: false });
  });

  it("describes nothing to preview until it has a type and a date", () => {
    expect(toLeaveRange(emptyApplyForm())).toBeNull();
    expect(toLeaveRange(emptyApplyForm("cl"))).toBeNull();
  });

  it("turns a one-day request into the right halves", () => {
    const day = run(pick("2026-12-14"));
    expect(toLeaveRange(day)).toEqual({ leave_type_id: "cl", start_date: "2026-12-14", end_date: "2026-12-14", start_half: "first", end_half: "second" });
    expect(toLeaveRange(applyFormReducer(day, { type: "setDayPart", dayPart: "first" }))).toMatchObject({ start_half: "first", end_half: "first" });
    expect(toLeaveRange(applyFormReducer(day, { type: "setDayPart", dayPart: "second" }))).toMatchObject({ start_half: "second", end_half: "second" });
  });

  it("lets a longer request start after lunch and end at lunch", () => {
    const form = run(pick("2026-12-14"), pick("2026-12-16"), { type: "setStartAfternoon", value: true }, { type: "setEndMorning", value: true });
    expect(toLeaveRange(form)).toEqual({ leave_type_id: "cl", start_date: "2026-12-14", end_date: "2026-12-16", start_half: "second", end_half: "first" });
  });

  it("keeps the reason and the type as typed", () => {
    const form = run({ type: "setReason", reason: "Family visit" }, { type: "chooseType", leaveTypeId: "el" });
    expect(form).toMatchObject({ reason: "Family visit", leaveTypeId: "el" });
  });
});
