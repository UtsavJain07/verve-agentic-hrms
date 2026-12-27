import { describe, expect, it } from "vitest";

import { describeFailure, describeProblem, isProblemOf, problemSlug } from "@/lib/problem-messages";
import { ProblemError } from "@/lib/problem";

/** The kinds of problem that uploads, careers, recruiting and onboarding answer with. */
const HIRING_PROBLEMS = [
  "file-too-large",
  "payload-too-large",
  "unsupported-file-type",
  "empty-file",
  "sandbox-email",
  "hiring-manager-invalid",
  "grade-band-invalid",
  "reason-required",
  "interview-slot",
  "panel-invalid",
  "offer-template-invalid",
  "template-invalid",
  "not-on-panel",
  "not-your-task",
  "requisition-state",
  "open-applications",
  "requisition-filled",
  "application-stage",
  "offer-live",
  "already-applied",
  "already-hired",
  "interview-state",
  "scorecard-exists",
  "offer-state",
  "offer-exists",
  "offer-not-accepted",
  "task-state",
  "template-exists",
  "has-open-requisitions",
];

/** The kinds of problem the policy library answers with, besides the upload ones above. */
const KNOWLEDGE_PROBLEMS = ["document-exists", "draft-exists", "version-unchanged", "version-state", "not-indexed", "audience-invalid", "effective-date-invalid"];

/** The kinds of problem Vera's conversations, runs and proposals answer with. */
const COPILOT_PROBLEMS = ["run-active", "run-not-waiting", "run-finished", "run-not-interrupted", "action-decided", "preview-changed", "action-args-invalid"];
const TOKEN_PROBLEMS = ["token-limit", "token-name-taken", "scope-not-available"];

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

  it.each(HIRING_PROBLEMS)("has a headline and an explanation of its own for %s", (slug) => {
    const message = describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 409 });
    expect(message.title).not.toBe(slug);
    expect(message.title).toMatch(/^[A-Z]/);
    expect(message.detail).not.toBe("Try again in a moment.");
  });

  it("explains each hiring problem differently", () => {
    const titles = HIRING_PROBLEMS.map((slug) => describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 409 }).title);
    expect(new Set(titles).size).toBe(HIRING_PROBLEMS.length);
  });

  it.each(KNOWLEDGE_PROBLEMS)("has a headline and an explanation of its own for the policy problem %s", (slug) => {
    const message = describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 409 });
    expect(message.title).not.toBe(slug);
    expect(message.title).toMatch(/^[A-Z]/);
    expect(message.detail).not.toBe("Try again in a moment.");
  });

  it("explains each policy problem differently from the others", () => {
    const titles = [...HIRING_PROBLEMS, ...KNOWLEDGE_PROBLEMS].map((slug) => describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 409 }).title);
    expect(new Set(titles).size).toBe(HIRING_PROBLEMS.length + KNOWLEDGE_PROBLEMS.length);
  });

  it.each(COPILOT_PROBLEMS)("has a headline and an explanation of its own for Vera's problem %s", (slug) => {
    const message = describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 409 });
    expect(message.title).not.toBe(slug);
    expect(message.title).toMatch(/^[A-Z]/);
    expect(message.detail).not.toBe("Try again in a moment.");
  });

  it.each(TOKEN_PROBLEMS)("has a headline and an explanation of its own for the access token problem %s", (slug) => {
    const message = describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 409 });
    expect(message.title).not.toBe(slug);
    expect(message.title).toMatch(/^[A-Z]/);
    expect(message.detail).not.toBe("Try again in a moment.");
  });

  it("explains each of Vera's problems differently from all the others", () => {
    const slugs = [...HIRING_PROBLEMS, ...KNOWLEDGE_PROBLEMS, ...COPILOT_PROBLEMS, ...TOKEN_PROBLEMS];
    const titles = slugs.map((slug) => describeProblem({ type: `urn:verve:problem:${slug}`, title: slug, status: 409 }).title);
    expect(new Set(titles).size).toBe(slugs.length);
  });

  it("tells the person to check a changed proposal again, in the words the approval card uses", () => {
    expect(describeProblem({ type: "urn:verve:problem:preview-changed", title: "x", status: 409 }).title).toBe("Something changed since you looked");
  });

  it("lists the field errors of an edit that cannot be made, under its own headline", () => {
    const message = describeProblem({
      type: "urn:verve:problem:action-args-invalid",
      title: "x",
      status: 422,
      errors: [{ pointer: "/body/decisions/0/args/end_date", detail: "Your balance does not cover these days." }],
    });
    expect(message).toEqual({ title: "Your edit needs another look", detail: "Your balance does not cover these days." });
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
