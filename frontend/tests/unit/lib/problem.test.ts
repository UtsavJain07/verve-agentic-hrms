import { describe, expect, it } from "vitest";

import { ProblemError, isProblem, toDisplayProblem } from "@/lib/problem";

describe("isProblem", () => {
  it("needs a type, a title and a numeric status", () => {
    expect(isProblem({ type: "about:blank", title: "Not found", status: 404 })).toBe(true);
    expect(isProblem({ type: "about:blank", title: "Not found", status: "404" })).toBe(false);
    expect(isProblem({ title: "Not found", status: 404 })).toBe(false);
    expect(isProblem("Not found")).toBe(false);
  });
});

describe("toDisplayProblem", () => {
  it("shows a ProblemError's own details", () => {
    const problem = { type: "urn:verve:problem:conflict", title: "Version conflict", status: 409, request_id: "r-1" };
    expect(toDisplayProblem(new ProblemError(problem))).toEqual(problem);
  });

  it("turns any other error into a generic problem, quoting the server digest as the reference", () => {
    const error = Object.assign(new Error("database password is wrong"), { digest: "1234567890" });
    const problem = toDisplayProblem(error);
    expect(problem).toMatchObject({ status: 500, title: "Something went wrong", request_id: "1234567890" });
    expect(JSON.stringify(problem)).not.toContain("password");
  });

  it("handles values that are not errors at all", () => {
    expect(toDisplayProblem("boom")).toMatchObject({ status: 500, request_id: null });
  });
});
