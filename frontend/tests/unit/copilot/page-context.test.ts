import { describe, expect, it } from "vitest";

import { pageContextFor } from "@/lib/copilot/page-context";

const PERSON = "0193a7c2-0000-7000-8000-00000000f001";

describe("the page context sent with a message", () => {
  it.each([
    ["/app", { page: "/app" }],
    ["/app/leave", { page: "/app/leave" }],
    ["/app/leave?tab=history#top", { page: "/app/leave" }],
    ["/app/admin/ai-usage", { page: "/app/admin/ai-usage" }],
    ["/app/a/b/c/d", { page: "/app/a/b/c" }],
  ])("is the path for %s", (path, expected) => {
    expect(pageContextFor(path)).toEqual(expected);
  });

  it("names the record on a page about one, without its id in the path", () => {
    expect(pageContextFor(`/app/people/${PERSON}`)).toEqual({ page: "/app/people", entity_type: "employee", entity_id: PERSON });
    expect(pageContextFor(`/app/payroll/runs/${PERSON.toUpperCase()}/payslips`)).toEqual({ page: "/app/payroll/runs", entity_type: "payroll_run", entity_id: PERSON });
    expect(pageContextFor(`/app/vera/runs/${PERSON}`)).toEqual({ page: "/app/vera/runs", entity_type: "agent_run", entity_id: PERSON });
  });

  it("leaves an id out when the page is not one about a record of a known kind", () => {
    expect(pageContextFor(`/app/approvals/${PERSON}`)).toEqual({ page: "/app/approvals" });
  });

  it("falls back to /app for anything that is not an app page, or does not fit the API's rule", () => {
    expect(pageContextFor("/careers")).toEqual({ page: "/app" });
    expect(pageContextFor("/app/leave_page")).toEqual({ page: "/app" });
    expect(pageContextFor("/app/leave/history_old")).toEqual({ page: "/app/leave" });
  });
});
