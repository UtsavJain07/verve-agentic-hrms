import { describe, expect, it } from "vitest";

import type { BulkDecisionResult } from "@/lib/api/types";
import { bulkSummary, decisionFailure, nextAfter, withLeaving, withoutApproval } from "@/lib/approvals/decisions";
import { dueText, reasonOf, subjectOf } from "@/lib/approvals/format";
import { inboxCommandFor, stepIndex } from "@/lib/approvals/keyboard";
import { ProblemError } from "@/lib/problem";

import { leaveApproval } from "../../support/approvals";

const NOW = Date.parse("2026-12-10T04:30:00Z");
const HOUR = 3_600_000;

function problem(slug: string, status: number, detail?: string): ProblemError {
  return new ProblemError({ type: `urn:verve:problem:${slug}`, title: slug, status, detail });
}

describe("how an approval reads", () => {
  it("names the leave, its dates and its length", () => {
    expect(subjectOf(leaveApproval("a1", "Priya Nair"))).toBe("Casual leave, Mon 14 Dec to Tue 15 Dec (2 days)");
  });

  it("names an attendance correction, and where the work was done", () => {
    const correction = leaveApproval("a2", "Priya Nair", {
      subject_type: "regularisation",
      leave: null,
      regularisation: { work_date: "2026-12-08", check_in: "09:30", check_out: "18:00", mode: "wfh", reason: "Forgot to clock in" },
    });
    expect(subjectOf(correction)).toBe("Attendance correction for Tue 8 Dec, 09:30 to 18:00 from home");
    expect(reasonOf(correction)).toBe("Forgot to clock in");
  });

  it("says how soon a decision is due", () => {
    expect(dueText(new Date(NOW - HOUR).toISOString(), NOW)).toEqual({ text: "Overdue", overdue: true });
    expect(dueText(new Date(NOW + 5 * HOUR).toISOString(), NOW)).toEqual({ text: "Due in 5 h", overdue: false });
    expect(dueText(new Date(NOW + 30 * HOUR).toISOString(), NOW)).toEqual({ text: "Due in 1 day", overdue: false });
    expect(dueText(new Date(NOW + 50 * HOUR).toISOString(), NOW)).toEqual({ text: "Due in 2 days", overdue: false });
  });
});

describe("the inbox keys", () => {
  function press(key: string, init: Partial<KeyboardEvent> & { target?: EventTarget | null } = {}) {
    return inboxCommandFor({ key, altKey: false, ctrlKey: false, metaKey: false, defaultPrevented: false, target: document.body, ...init });
  }

  it("map A, R, J and K to their commands, in either case", () => {
    expect(press("a")).toBe("approve");
    expect(press("R")).toBe("reject");
    expect(press("j")).toBe("next");
    expect(press("k")).toBe("previous");
    expect(press("x")).toBeNull();
  });

  it("leave shortcuts of the browser and the system alone", () => {
    expect(press("a", { ctrlKey: true })).toBeNull();
    expect(press("r", { metaKey: true })).toBeNull();
    expect(press("j", { altKey: true })).toBeNull();
    expect(press("k", { defaultPrevented: true })).toBeNull();
  });

  it("never fire while someone types, or inside a dialog", () => {
    const note = document.createElement("textarea");
    const search = Object.assign(document.createElement("input"), { type: "search" });
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    const inDialog = dialog.appendChild(document.createElement("button"));
    expect(press("a", { target: note })).toBeNull();
    expect(press("a", { target: search })).toBeNull();
    expect(press("a", { target: inDialog })).toBeNull();
  });

  it("still work on a ticked checkbox, which takes no typing", () => {
    const box = Object.assign(document.createElement("input"), { type: "checkbox" });
    expect(press("a", { target: box })).toBe("approve");
  });

  it("stop at either end of the stack", () => {
    expect(stepIndex(0, "previous", 3)).toBe(0);
    expect(stepIndex(0, "next", 3)).toBe(1);
    expect(stepIndex(2, "next", 3)).toBe(2);
    expect(stepIndex(0, "next", 0)).toBe(0);
  });
});

describe("decisions in the inbox", () => {
  const first = leaveApproval("a1", "Priya Nair");
  const second = leaveApproval("a2", "Kabir Shah");
  const third = leaveApproval("a3", "Meera Iyer");

  it("keep a decided card in its place until its stamp has been seen", () => {
    expect(withLeaving([first, third], { approval: second, index: 1 })).toEqual([first, second, third]);
    expect(withLeaving([first, second], { approval: second, index: 1 })).toEqual([first, second]);
    expect(withLeaving([first], { approval: third, index: 5 })).toEqual([first, third]);
    expect(withLeaving([first], null)).toEqual([first]);
  });

  it("drop a card from the inbox once it has left", () => {
    expect(withoutApproval({ items: [first, second], next_cursor: null }, "a1")).toEqual({ items: [second], next_cursor: null });
    expect(withoutApproval(undefined, "a1")).toBeUndefined();
  });

  it("show the card that takes the decided one's place, else the one before it", () => {
    expect(nextAfter([first, second, third], "a2")).toBe("a3");
    expect(nextAfter([first, second, third], "a3")).toBe("a2");
    expect(nextAfter([first], "a1")).toBeNull();
  });

  it("explain a failed decision and say what happens to the card", () => {
    expect(decisionFailure(problem("precondition-failed", 412), "Priya Nair")).toEqual({
      kind: "stale",
      message: "Priya Nair's request changed while you were reading it. The card now shows the latest version: check it and decide again.",
    });
    expect(decisionFailure(problem("approval-decided", 409), "Priya Nair").kind).toBe("gone");
    expect(decisionFailure(problem("approval-not-yours", 403), "Priya Nair")).toEqual({
      kind: "gone",
      message: "Priya Nair's request is no longer yours to decide, so it has left your inbox.",
    });
    expect(decisionFailure(problem("insufficient-balance", 422, "Only 1 day is left."), "Priya Nair")).toEqual({
      kind: "failed",
      message: "Not enough leave left. Only 1 day is left.",
    });
    expect(decisionFailure(new Error("boom"), "Priya Nair").kind).toBe("failed");
  });

  it("sum up a bulk approval, with the reasons some were not approved", () => {
    const ok = { id: "a1", status: 200, approval: first, problem_type: null, detail: null };
    const stale = { id: "a2", status: 412, approval: null, problem_type: "urn:verve:problem:precondition-failed", detail: "Changed." };
    const decided = { id: "a3", status: 409, approval: null, problem_type: "urn:verve:problem:approval-decided", detail: "Already approved." };
    const all: BulkDecisionResult = { results: [ok, { ...ok, id: "a2" }], succeeded: 2, failed: 0 };
    expect(bulkSummary(all)).toBe("Approved 2 requests.");
    expect(bulkSummary({ results: [ok, stale, decided], succeeded: 1, failed: 2 })).toBe(
      "Approved 1 request. 2 requests could not be approved: This changed while you were looking; Already decided.",
    );
    expect(bulkSummary({ results: [stale], succeeded: 0, failed: 1 })).toBe("1 request could not be approved: This changed while you were looking.");
  });
});
