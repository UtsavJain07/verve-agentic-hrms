import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Approvals } from "@/components/approvals/approvals";
import type { Approval } from "@/lib/api/types";
import { subjectOf } from "@/lib/approvals/format";
import { decidesInBulk, rubricOf, rubricSubject, rubricSubjectOf, type RubricSubject } from "@/lib/approvals/subjects";

import { leaveApproval } from "../../support/approvals";

vi.mock("motion/react", () => import("../../support/motion"));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const SUBJECT: RubricSubject = {
  id: "rubric-2",
  requisition_id: "req-1",
  job_title: "Backend Engineer",
  revision: 2,
  drafted_by_ai: true,
  criteria: [
    { id: "c1", name: "Python", description: "Evidence of Python in recent work.", weight: 35, must_have: true },
    { id: "c2", name: "Postgres", description: "Evidence of Postgres in recent work.", weight: 25, must_have: false },
    { id: "c3", name: "Testing", description: "Evidence of testing in recent work.", weight: 20, must_have: false },
    { id: "c4", name: "Communication", description: "Evidence of communication in recent work.", weight: 20, must_have: false },
  ],
};

/** A rubric HR sent for approval, waiting for another HR person. */
function rubricApproval(id: string, subject: RubricSubject = SUBJECT): Approval {
  return {
    ...leaveApproval(id, "Meera Iyer", {
      subject_type: "rubric",
      subject_id: subject.id,
      approver_rule: "hr",
      approver: null,
      leave: null,
      regularisation: null,
    }),
    rubric: subject,
  };
}

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** The API's side: the requests waiting for HR. */
let waiting: Approval[] = [];

beforeEach(() => {
  waiting = [rubricApproval("a1")];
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

describe("a screening rubric in the approvals inbox", () => {
  it("names the job and the revision", () => {
    expect(subjectOf(rubricApproval("a1"))).toBe("Screening rubric: Backend Engineer (revision 2)");
    expect(rubricSubject({ jobTitle: "Data Analyst", revision: 1 })).toBe("Screening rubric: Data Analyst (revision 1)");
  });

  it("reads the API's subject, and nothing for other approvals", () => {
    expect(rubricOf(rubricApproval("a1"))).toBe(SUBJECT);
    expect(rubricOf(leaveApproval("l1", "Arjun Mehta"))).toBeNull();
    expect(rubricSubjectOf(SUBJECT)).toEqual({
      jobTitle: "Backend Engineer",
      revision: 2,
      draftedByAi: true,
      criteria: [
        { name: "Python", weight: 35, mustHave: true },
        { name: "Postgres", weight: 25, mustHave: false },
        { name: "Testing", weight: 20, mustHave: false },
        { name: "Communication", weight: 20, mustHave: false },
      ],
    });
  });

  it("shows the job, the revision, each criterion with its weight and must-haves, and that AI drafted it", async () => {
    renderInbox();
    const card = await screen.findByTestId("approval-card");
    expect(within(card).getByTestId("approval-subject").textContent).toBe("Screening rubric: Backend Engineer (revision 2)");
    const brief = within(card).getByTestId("rubric-brief");
    within(brief).getByRole("heading", { name: "Screening rubric" });
    within(brief).getByText("Drafted with AI");
    const rows = [...brief.querySelectorAll("dl > div")].map((row) => [row.querySelector("dt")?.textContent, row.querySelector("dd")?.textContent]);
    expect(rows).toEqual([
      ["Job", "Backend Engineer"],
      ["Revision", "2"],
    ]);
    const criteria = within(within(brief).getByRole("list", { name: "Criteria" })).getAllByRole("listitem");
    expect(criteria.map((item) => item.textContent)).toEqual(["PythonMust-haveWeight 35", "PostgresWeight 25", "TestingWeight 20", "CommunicationWeight 20"]);
    expect(brief.textContent).toContain("Approving makes this the rubric the job's AI screening scores against");
  });

  it("leaves out the AI badge for a rubric written by hand", async () => {
    waiting = [rubricApproval("a1", { ...SUBJECT, drafted_by_ai: false })];
    renderInbox();
    const brief = await screen.findByTestId("rubric-brief");
    expect(within(brief).queryByText("Drafted with AI")).toBeNull();
  });

  it("is decided on its own, read whole, never ticked into a bulk approval", async () => {
    expect(decidesInBulk(rubricApproval("a1"))).toBe(false);
    expect(decidesInBulk(leaveApproval("l1", "Arjun Mehta"))).toBe(true);
    waiting = [rubricApproval("a1"), leaveApproval("l1", "Arjun Mehta")];
    renderInbox();
    await screen.findByTestId("rubric-brief");
    const items = screen.getAllByTestId("inbox-item");
    const rubricItem = items.find((item) => item.dataset.approvalId === "a1") as HTMLElement;
    const leaveItem = items.find((item) => item.dataset.approvalId === "l1") as HTMLElement;
    expect(within(rubricItem).queryByRole("checkbox")).toBeNull();
    expect(within(leaveItem).getByRole("checkbox")).toBeTruthy();
  });

  it("is approved from the keyboard and stamped like every other card", async () => {
    renderInbox();
    await screen.findByTestId("rubric-brief");
    act(() => {
      fireEvent.keyDown(document.body, { key: "a" });
    });
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith("/approvals/{approval_id}/decide", {
        params: { path: { approval_id: "a1" }, header: { "If-Match": '"1"' } },
        body: { decision: "approve", note: null },
      }),
    );
    expect((await screen.findByTestId("stamp")).getAttribute("data-decision")).toBe("approve");
  });
});
