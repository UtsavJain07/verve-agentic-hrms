import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Approvals } from "@/components/approvals/approvals";
import ApprovalsView from "@/components/approvals/approvals-view";
import type { Approval } from "@/lib/api/types";
import { decisionFailure, failureFor, proposalFailure } from "@/lib/approvals/decisions";
import { PROPOSED_BY_VERA, deadlineText, reasonOf, requestName, requesterName, subjectOf } from "@/lib/approvals/format";
import { agentActionOf, agentActionSubjectOf, conversationHref, type AgentActionSubject } from "@/lib/approvals/subjects";
import { ProblemError } from "@/lib/problem";

import { leaveApproval, person, withImpact } from "../../support/approvals";

vi.mock("motion/react", () => import("../../support/motion"));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

function problem(slug: string, status: number) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status }, status);
}

const THREAD_ID = "0193a7c2-0000-7000-8000-0000000b0001";
const NOW = Date.parse("2026-10-26T06:30:00Z");

function proposalSubject(overrides: Partial<AgentActionSubject> = {}): AgentActionSubject {
  return {
    tool: "request_leave",
    summary: "Casual leave, Thu 29 Oct to Fri 30 Oct 2026 (2 days)",
    preview: {
      title: "Apply for casual leave",
      rows: [
        { label: "Dates", after: "Thu 29 Oct to Fri 30 Oct 2026" },
        { label: "Casual leave balance", before: "8", after: "6" },
      ],
      flags: ["Rohan Kulkarni is also out on Fri 30 Oct."],
      notes: ["Arjun Mehta decides it once you approve."],
    },
    preview_sha256: "b".repeat(64),
    risk: "low",
    run_id: "0193a7c2-0000-7000-8000-0000000a0001",
    thread_id: THREAD_ID,
    expires_at: "2026-10-27T05:30:00Z",
    ...overrides,
  };
}

/** A proposal of Vera's waiting in Priya's own inbox: Priya asked, and only Priya decides. */
function proposalApproval(id: string, overrides: Partial<AgentActionSubject> = {}): Approval {
  return {
    ...leaveApproval(id, "Priya Nair", {
      kind: "agent_action",
      approver_rule: "requester",
      approver: person("Priya Nair"),
      leave: null,
      due_at: "2026-10-27T05:30:00Z",
    }),
    subject_type: "agent_action",
    agent_action: proposalSubject(overrides),
  };
}

describe("a proposal of Vera's, as the inbox words it", () => {
  const proposal = proposalApproval("p1");
  const business = leaveApproval("a1", "Priya Nair");

  it("is told apart from a business request by its kind", () => {
    expect(agentActionOf(proposal)?.tool).toBe("request_leave");
    expect(agentActionOf(business)).toBeNull();
    // A business approval never reads as a proposal, whatever it carries.
    expect(agentActionOf({ ...business, agent_action: proposalSubject() })).toBeNull();
  });

  it("names Vera, says what it would do, and has no reason of its own", () => {
    expect(subjectOf(proposal)).toBe("Casual leave, Thu 29 Oct to Fri 30 Oct 2026 (2 days)");
    expect(reasonOf(proposal)).toBeNull();
    expect(requestName(proposal)).toBe("Vera's proposal");
    expect(requesterName(proposal)).toBe("Vera");
    expect(requestName(business)).toBe("Priya Nair's request");
    expect(PROPOSED_BY_VERA).toBe("Proposed by Vera at your request");
  });

  it("lapses a day after it was made, where a request is due", () => {
    expect(deadlineText(proposal, NOW)).toEqual({ text: "Expires in 23 h", overdue: false });
    expect(deadlineText(proposal, Date.parse("2026-10-27T06:00:00Z"))).toEqual({ text: "Expired", overdue: true });
    expect(deadlineText(business, Date.parse("2026-12-10T04:30:00Z"))).toEqual({ text: "Due in 2 days", overdue: false });
  });

  it("shows its preview as the brief, and leads back to its conversation", () => {
    expect(agentActionSubjectOf(proposalSubject())).toEqual({
      summary: "Casual leave, Thu 29 Oct to Fri 30 Oct 2026 (2 days)",
      title: "Apply for casual leave",
      rows: [
        { label: "Dates", before: null, after: "Thu 29 Oct to Fri 30 Oct 2026" },
        { label: "Casual leave balance", before: "8", after: "6" },
      ],
      flags: ["Rohan Kulkarni is also out on Fri 30 Oct."],
      notes: ["Arjun Mehta decides it once you approve."],
      risk: "low",
      conversationHref: `/app/vera?thread=${THREAD_ID}`,
      expiresAt: "2026-10-27T05:30:00Z",
    });
    expect(conversationHref("a b")).toBe("/app/vera?thread=a%20b");
  });

  it("sends the asker to the conversation when its preview changed, and words other failures as a request's", () => {
    const changed = new ProblemError({ type: "urn:verve:problem:preview-changed", title: "Preview changed", status: 409 });
    expect(proposalFailure(changed, "/app/vera?thread=t1")).toEqual({
      kind: "stale",
      message: "Something changed since Vera prepared this, so nothing was done. Check it again in the conversation.",
      link: { href: "/app/vera?thread=t1", label: "Open the conversation" },
    });
    const decided = new ProblemError({ type: "urn:verve:problem:approval-decided", title: "Already decided", status: 409 });
    expect(proposalFailure(decided, "/app/vera").message).toBe("Vera's proposal was already decided or withdrawn, so it has left your inbox.");
    expect(failureFor(changed, proposal).link?.href).toBe(`/app/vera?thread=${THREAD_ID}`);
    expect(failureFor(decided, business)).toEqual(decisionFailure(decided, "Priya Nair"));
  });
});

/* The inbox, with the API behind a mock. */

let waiting: Approval[] = [];

function serve() {
  api.GET.mockImplementation((path: string, init: { params: { path?: { approval_id: string }; query?: { status?: string } } }) => {
    if (path === "/approvals/{approval_id}") {
      const approval = waiting.find((item) => item.id === init.params.path?.approval_id);
      return approval ? answer(approval.kind === "agent_action" ? { ...approval, impact: null } : withImpact(approval)) : problem("not-found", 404);
    }
    if (init.params.query?.status === "pending") {
      return answer({ items: waiting, next_cursor: null });
    }
    return answer({ items: [], next_cursor: null });
  });
  api.POST.mockImplementation((_path: string, init: { params: { path: { approval_id: string } }; body: { decision: string } }) => {
    const approval = waiting.find((item) => item.id === init.params.path.approval_id)!;
    waiting = waiting.filter((item) => item.id !== approval.id);
    return answer({ ...approval, status: init.body.decision === "approve" ? "approved" : "rejected", version: approval.version + 1 });
  });
}

function renderInbox() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Approvals />
    </QueryClientProvider>,
  );
}

function decideCalls() {
  return api.POST.mock.calls.filter(([path]) => path === "/approvals/{approval_id}/decide");
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  waiting = [proposalApproval("p1"), leaveApproval("a2", "Rohan Kulkarni")];
  serve();
});

describe("Vera's proposals in the inbox", () => {
  it("shows the proposal as Vera's, at the asker's request, with its preview, risk and conversation", async () => {
    renderInbox();
    const card = await screen.findByTestId("approval-card");

    expect(within(card).getByRole("heading", { level: 2, name: "Proposed by Vera at your request" })).toBeTruthy();
    expect(within(card).getByTestId("approval-subject").textContent).toBe("Casual leave, Thu 29 Oct to Fri 30 Oct 2026 (2 days)");
    const brief = within(card).getByTestId("agent-action-brief");
    expect(within(brief).getByRole("heading", { level: 3, name: "Apply for casual leave" })).toBeTruthy();
    expect(within(brief).getByTestId("preview-rows").textContent).toContain("Casual leave balance8becomes6");
    expect(within(brief).getByRole("list", { name: "Warnings" }).textContent).toBe("Rohan Kulkarni is also out on Fri 30 Oct.");
    expect(within(brief).getByTestId("risk-chip").textContent).toBe("Low risk");
    expect(within(brief).getByRole("link", { name: "Open the conversation" }).getAttribute("href")).toBe(`/app/vera?thread=${THREAD_ID}`);
    expect(within(card).getByLabelText("Note (optional)")).toBeTruthy();
    // Approve and Reject only: a proposal is edited in its conversation, never here.
    expect(within(card).getAllByRole("button").map((button) => button.textContent)).toEqual(["Reject", "Approve"]);
    expect(within(card).queryByTestId("impact-brief")).toBeNull();

    const [first] = screen.getAllByTestId("inbox-item");
    expect(first!.textContent).toContain("Vera");
    expect(within(first!).getByRole("checkbox", { name: "Select Vera's proposal" })).toBeTruthy();
  });

  it("approves with A, as any request: the same stamp, then the next card", async () => {
    renderInbox();
    await screen.findByTestId("approval-card");

    act(() => {
      fireEvent.keyDown(document.body, { key: "a" });
    });

    expect((await screen.findByTestId("stamp")).getAttribute("data-decision")).toBe("approve");
    expect(decideCalls()[0]?.[1]).toMatchObject({ params: { path: { approval_id: "p1" } }, body: { decision: "approve", note: null } });
    await waitFor(() => expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("a2"), { timeout: 2_000 });
    expect(screen.getByText("Approved Vera's proposal.")).toBeTruthy();
  });

  it("rejects with R and its note", async () => {
    renderInbox();
    const card = await screen.findByTestId("approval-card");
    fireEvent.change(within(card).getByLabelText("Note (optional)"), { target: { value: "Not those dates after all" } });
    fireEvent.click(within(card).getByRole("button", { name: "Reject" }));

    expect((await screen.findByTestId("stamp")).getAttribute("data-decision")).toBe("reject");
    expect(decideCalls()[0]?.[1]).toMatchObject({ body: { decision: "reject", note: "Not those dates after all" } });
  });

  it("does nothing when the preview changed, and leads to the conversation to check it again", async () => {
    renderInbox();
    const card = await screen.findByTestId("approval-card");
    const inboxReads = () => api.GET.mock.calls.filter(([path, init]) => path === "/approvals" && init.params.query?.status === "pending").length;
    const before = inboxReads();
    api.POST.mockImplementationOnce(() => problem("preview-changed", 409));

    fireEvent.click(within(card).getByRole("button", { name: "Approve" }));

    const notice = await screen.findByTestId("inbox-notice");
    expect(notice.textContent).toContain("Something changed since Vera prepared this, so nothing was done.");
    expect(within(notice).getByRole("link", { name: "Open the conversation" }).getAttribute("href")).toBe(`/app/vera?thread=${THREAD_ID}`);
    expect(screen.queryByTestId("stamp")).toBeNull();
    // The card stays, and the inbox is read again for the new preview.
    await waitFor(() => expect(inboxReads()).toBeGreaterThan(before));
    expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("p1");
  });
});

describe("the approvals page", () => {
  it("is open to everyone signed in: there is no permission check in front of the inbox", async () => {
    waiting = [proposalApproval("p1")];
    render(<ApprovalsView />);
    expect(await screen.findByRole("heading", { level: 2, name: "Proposed by Vera at your request" })).toBeTruthy();
    expect(screen.queryByText(/Approvals are for people who lead a team/)).toBeNull();
  });
});
