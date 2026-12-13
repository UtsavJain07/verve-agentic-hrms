import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Approvals } from "@/components/approvals/approvals";
import type { Approval } from "@/lib/api/types";
import { reasonOf, subjectOf } from "@/lib/approvals/format";
import { gradeRangeText, requisitionSubject, requisitionSubjectOf } from "@/lib/approvals/subjects";

import { requisitionApproval } from "../../support/approvals";

vi.mock("motion/react", () => import("../../support/motion"));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** The API's side: the requests waiting for HR. */
let waiting: Approval[] = [];

beforeEach(() => {
  waiting = [requisitionApproval("r1", "Arjun Mehta")];
  api.GET.mockImplementation((path: string, init: { params: { path?: { approval_id: string }; query?: { status?: string } } }) => {
    if (path === "/approvals/{approval_id}") {
      const approval = waiting.find((item) => item.id === init.params.path?.approval_id);
      return approval ? answer({ ...approval, impact: null }) : answer({ type: "urn:verve:problem:not-found", title: "Not found", status: 404 }, 404);
    }
    return answer({ items: init.params.query?.status === "pending" ? waiting : [], next_cursor: null });
  });
  api.POST.mockImplementation((_path: string, init: { params: { path: { approval_id: string } }; body: { decision: string } }) => {
    const approval = waiting.find((item) => item.id === init.params.path.approval_id)!;
    waiting = waiting.filter((item) => item.id !== approval.id);
    return answer({ ...approval, status: init.body.decision === "approve" ? "approved" : "rejected", version: approval.version + 1 });
  });
});

function renderInbox() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Approvals />
    </QueryClientProvider>,
  );
}

describe("a job opening in the approvals inbox", () => {
  it("names the job and its openings", () => {
    const approval = requisitionApproval("r1", "Arjun Mehta");
    expect(subjectOf(approval)).toBe("Job opening: Backend Engineer (2 openings)");
    expect(requisitionSubject({ title: "Data Analyst", openings: 1 })).toBe("Job opening: Data Analyst (1 opening)");
    expect(reasonOf(approval)).toBeNull();
  });

  it("says the grade range in words", () => {
    expect(gradeRangeText("L2", "L3")).toBe("L2 to L3");
    expect(gradeRangeText("L3", "L3")).toBe("L3");
    expect(gradeRangeText("L2", null)).toBe("L2 or above");
    expect(gradeRangeText(null, "L3")).toBe("Up to L3");
    expect(gradeRangeText(null, null)).toBeNull();
  });

  it("reads the API's subject", () => {
    expect(requisitionSubjectOf(requisitionApproval("r1", "Arjun Mehta").requisition!)).toEqual({
      title: "Backend Engineer",
      department: "Engineering",
      office: "Bengaluru",
      employmentType: "full_time",
      openings: 2,
      gradeFrom: "L2",
      gradeTo: "L3",
      hiringManager: "Arjun Mehta",
    });
  });

  it("shows the role, where it sits, its openings, grades and hiring manager, and no pay", async () => {
    renderInbox();
    const card = await screen.findByTestId("approval-card");
    expect(within(card).getByTestId("approval-subject").textContent).toBe("Job opening: Backend Engineer (2 openings)");
    const brief = within(card).getByTestId("requisition-brief");
    within(brief).getByRole("heading", { name: "Job opening" });
    const rows = [...brief.querySelectorAll("dl > div")].map((row) => [row.querySelector("dt")?.textContent, row.querySelector("dd")?.textContent]);
    expect(rows).toEqual([
      ["Department", "Engineering"],
      ["Office", "Bengaluru"],
      ["Employment", "Full time"],
      ["Openings", "2"],
      ["Grade", "L2 to L3"],
      ["Hiring manager", "Arjun Mehta"],
    ]);
    expect(brief.textContent).toContain("Approving opens the job");
    expect(card.textContent).not.toMatch(/₹|CTC|salary/i);
  });

  it("is decided from the keyboard like every other card", async () => {
    renderInbox();
    await screen.findByTestId("approval-card");
    act(() => {
      fireEvent.keyDown(document.body, { key: "a" });
    });
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith("/approvals/{approval_id}/decide", {
        params: { path: { approval_id: "r1" }, header: { "If-Match": '"1"' } },
        body: { decision: "approve", note: null },
      }),
    );
    expect((await screen.findByTestId("stamp")).getAttribute("data-decision")).toBe("approve");
  });
});
