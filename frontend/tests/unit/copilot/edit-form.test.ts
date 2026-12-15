import { describe, expect, it } from "vitest";

import { actionArgs, argsProblems, editFields, editedArgs, initialValues, validateEdit } from "@/lib/copilot/edit-form";

import { leaveCard, regularisationCard } from "../../support/copilot";

const LEAVE_FIELDS = editFields(["leave_type", "start", "end", "start_half", "reason"]);

describe("the fields an edit offers", () => {
  it("knows the leave and attendance fields, and names an unknown one in words", () => {
    expect(editFields(["start", "check_in", "cost_centre"]).map((field) => [field.name, field.label, field.kind, field.optional])).toEqual([
      ["start", "First day", "date", false],
      ["check_in", "Checked in at", "time", false],
      ["cost_centre", "Cost centre", "line", true],
    ]);
  });

  it("starts from the action's arguments as text", () => {
    expect(initialValues(LEAVE_FIELDS, { leave_type: "CL", start: "2026-10-29", end: "2026-10-30", reason: "Family visit", days: 2 })).toEqual({
      leave_type: "CL",
      start: "2026-10-29",
      end: "2026-10-30",
      start_half: "",
      reason: "Family visit",
    });
    expect(initialValues(LEAVE_FIELDS, null).start).toBe("");
  });
});

describe("checking an edit in the browser, with the API's limits", () => {
  const valid = { leave_type: "CL", start: "2026-10-29", end: "2026-10-30", start_half: "", reason: "Family visit" };

  it("accepts a sound edit", () => {
    expect(validateEdit(LEAVE_FIELDS, valid)).toEqual({});
  });

  it("asks for what is required, real dates, a reason long enough and an end on or after the start", () => {
    expect(validateEdit(LEAVE_FIELDS, { ...valid, leave_type: "", start: "2026-02-30", reason: "ok" })).toEqual({
      leave_type: "Enter leave type.",
      start: "Enter a date such as 2026-10-29.",
      reason: "Write at least 3 characters.",
    });
    expect(validateEdit(LEAVE_FIELDS, { ...valid, end: "2026-10-28" })).toEqual({ end: "The last day comes on or after the first day." });
    expect(validateEdit(LEAVE_FIELDS, { ...valid, reason: "x".repeat(201) })).toEqual({ reason: "Keep it to 200 characters." });
  });

  it("wants times of day, and checking out after checking in", () => {
    const fields = editFields(["check_in", "check_out"]);
    expect(validateEdit(fields, { check_in: "9:30", check_out: "18:00" })).toEqual({ check_in: "Enter a time such as 09:30." });
    expect(validateEdit(fields, { check_in: "18:00", check_out: "09:30" })).toEqual({ check_out: "Checking out comes after checking in." });
  });
});

describe("the arguments an edit sends", () => {
  it("keeps the action's other arguments, puts the edited ones in place and leaves out an emptied optional field", () => {
    const args = { leave_type: "CL", start: "2026-10-29", end: "2026-10-30", start_half: "first", reason: "Family visit", days: 2 };
    expect(editedArgs(args, LEAVE_FIELDS, { leave_type: "EL", start: "2026-10-29", end: "2026-10-29", start_half: "", reason: "  Family visit, one day  " })).toEqual({
      leave_type: "EL",
      start: "2026-10-29",
      end: "2026-10-29",
      reason: "Family visit, one day",
      days: 2,
    });
  });

  it("reads the API's objections to the decision at its index of the batch, by field", () => {
    const problem = {
      type: "urn:verve:problem:action-args-invalid",
      title: "Invalid",
      status: 422,
      errors: [
        { pointer: "/body/decisions/1/args/end", detail: "The last day falls on a holiday." },
        { pointer: "/body/decisions/0/args/start", detail: "Not this one." },
        { pointer: "/body/decisions/1/note", detail: "Something else." },
      ],
    };
    expect(argsProblems(problem, 1)).toEqual({ byField: { end: "The last day falls on a holiday." }, other: ["Not this one.", "Something else."] });
  });
});

describe("where an edit starts from", () => {
  it("is the card's own arguments", () => {
    expect(actionArgs(leaveCard(), [leaveCard()], [])).toEqual(leaveCard().args);
  });

  it("falls back to the tool call that proposed it when the card's arguments are empty", () => {
    const first = leaveCard({ args: {} });
    const second = leaveCard({ id: "second", ordinal: 2, args: {} });
    const other = regularisationCard({ args: {} });
    const calls = [
      { tool: "request_leave", args: { start: "2026-10-29" } },
      { tool: "request_regularisation", args: { work_date: "2026-10-26" } },
      { tool: "request_leave", args: { start: "2026-11-05" } },
    ];
    const cards = [first, other, second];
    expect(actionArgs(second, cards, calls)).toEqual({ start: "2026-11-05" });
    expect(actionArgs(other, cards, calls)).toEqual({ work_date: "2026-10-26" });
    expect(actionArgs(first, cards, [])).toBeNull();
  });
});
