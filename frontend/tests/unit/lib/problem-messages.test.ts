import { describe, expect, it } from "vitest";

import { describeFailure, describeProblem, isProblemOf, problemSlug } from "@/lib/problem-messages";
import { ProblemError } from "@/lib/problem";

describe("problem messages", () => {
  it("reads the kind of a problem from its type", () => {
    expect(problemSlug("urn:verve:problem:leave-overlap")).toBe("leave-overlap");
    expect(problemSlug("about:blank")).toBeNull();
  });

  it("recognises the API's problems by kind", () => {
    const error = new ProblemError({ type: "urn:verve:problem:leave-overlap", title: "Overlap", status: 409 });
    expect(isProblemOf(error, "leave-overlap")).toBe(true);
    expect(isProblemOf(error, "conflict")).toBe(false);
    expect(isProblemOf(new Error("leave-overlap"), "leave-overlap")).toBe(false);
  });

  it("never shows a raw problem type: each kind has a headline", () => {
    const message = describeProblem({ type: "urn:verve:problem:insufficient-balance", title: "insufficient-balance", status: 422 });
    expect(message.title).toBe("Not enough leave left");
    expect(message.title).not.toContain("insufficient");
    expect(message.detail).toBe("Your balance, less requests still waiting for a decision, does not cover these days.");
  });

  it("prefers the API's own detail, and lists field errors", () => {
    expect(describeProblem({ type: "urn:verve:problem:leave-not-cancellable", title: "x", status: 409, detail: "It has started." }).detail).toBe(
      "It has started.",
    );
    const invalid = describeProblem({
      type: "urn:verve:problem:validation-failed",
      title: "x",
      status: 422,
      errors: [
        { pointer: "/body/reason", detail: "Too short." },
        { pointer: "/body/end_date", detail: "Before the start." },
      ],
    });
    expect(invalid).toEqual({ title: "Some details need another look", detail: "Too short. Before the start." });
  });

  it("keeps the API's title for kinds it does not know", () => {
    expect(describeProblem({ type: "urn:verve:problem:brand-new", title: "Something new", status: 400 }).title).toBe("Something new");
  });

  it("describes errors that are not problems without technical words", () => {
    expect(describeFailure(new TypeError("Failed to fetch"))).toEqual({
      title: "Something went wrong",
      detail: "Nothing was changed. Try again in a moment.",
    });
  });
});
