import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Approvals } from "@/components/approvals/approvals";
import { McpActionBrief } from "@/components/approvals/mcp-action-brief";
import type { Approval } from "@/lib/api/types";
import { failureFor, mcpActionFailure } from "@/lib/approvals/decisions";
import { deadlineText, expiryText, minutesLeftText, reasonOf, requestName, requesterName, subjectOf } from "@/lib/approvals/format";
import { askedFrom, askedThroughToken, mcpActionOf, mcpActionSubjectOf, type McpActionSubject } from "@/lib/approvals/subjects";
import { ProblemError } from "@/lib/problem";

import { leaveApproval, person } from "../../support/approvals";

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

/* Asked at 06:30; an MCP action lapses 15 minutes later. */
const NOW = Date.parse("2026-12-24T06:33:00Z");
const EXPIRES = "2026-12-24T06:45:00Z";

function changeSubject(overrides: Partial<McpActionSubject> = {}): McpActionSubject {
  return {
    tool: "request_leave",
    summary: "Casual leave, Mon 28 Dec to Tue 29 Dec 2026 (2 days)",
    preview: {
      title: "Apply for casual leave",
      rows: [
        { label: "Dates", after: "Mon 28 Dec to Tue 29 Dec 2026" },
        { label: "Casual leave balance", before: "8", after: "6" },
      ],
      flags: ["Rohan Kulkarni is also out on Tue 29 Dec."],
      notes: ["Arjun Mehta decides it once you approve."],
    },
    preview_sha256: "c".repeat(64),
    risk: "medium",
    status: "proposed",
    token_id: "tok-1",
    token_name: "VS Code",
    client_name: "Visual Studio Code",
    expires_at: EXPIRES,
    ...overrides,
  };
}

/** A change an editor's agent asked for as Priya, waiting in Priya's own inbox: only Priya decides it. */
function changeApproval(id: string, overrides: Partial<McpActionSubject> = {}): Approval {
  return {
    ...leaveApproval(id, "Priya Nair", {
      kind: "agent_action",
      approver_rule: "requester",
      approver: person("Priya Nair"),
      leave: null,
      due_at: EXPIRES,
    }),
    subject_type: "mcp_action",
    agent_action: null,
    mcp_action: changeSubject(overrides),
  };
}

describe("a change asked for over MCP, as the inbox words it", () => {
  const change = changeApproval("m1");
  const business = leaveApproval("a1", "Priya Nair");

  it("is told apart by its subject, never by what it happens to carry", () => {
    expect(mcpActionOf(change)?.tool).toBe("request_leave");
    expect(mcpActionOf(business)).toBeNull();
    expect(mcpActionOf({ ...business, mcp_action: changeSubject() })).toBeNull();
  });

  it("names the token it came through, says what it would do, and has no reason of its own", () => {
    expect(subjectOf(change)).toBe("Casual leave, Mon 28 Dec to Tue 29 Dec 2026 (2 days)");
    expect(reasonOf(change)).toBeNull();
    expect(requestName(change)).toBe("the change asked through “VS Code”");
    expect(requesterName(change)).toBe("Asked through “VS Code”");
    expect(askedThroughToken("Laptop")).toBe("Asked through “Laptop”");
    expect(requestName(business)).toBe("Priya Nair's request");
  });

  it("counts down in minutes, as it lapses within the quarter hour", () => {
    expect(deadlineText(change, NOW)).toEqual({ text: "Expires in 12 min", overdue: false });
    expect(minutesLeftText(EXPIRES, Date.parse("2026-12-24T06:44:30Z"))).toEqual({ text: "Expires in 1 min", overdue: false });
    expect(minutesLeftText(EXPIRES, Date.parse("2026-12-24T06:45:00Z"))).toEqual({ text: "Expired", overdue: true });
    // Past an hour it reads as any other expiry.
    expect(minutesLeftText(EXPIRES, Date.parse("2026-12-24T04:00:00Z"))).toEqual(expiryText(EXPIRES, Date.parse("2026-12-24T04:00:00Z")));
  });

  it("shows its preview as the brief, with the client and token that asked", () => {
    const view = mcpActionSubjectOf(changeSubject());
    expect(view).toEqual({
      summary: "Casual leave, Mon 28 Dec to Tue 29 Dec 2026 (2 days)",
      title: "Apply for casual leave",
      rows: [
        { label: "Dates", before: null, after: "Mon 28 Dec to Tue 29 Dec 2026" },
        { label: "Casual leave balance", before: "8", after: "6" },
      ],
      flags: ["Rohan Kulkarni is also out on Tue 29 Dec."],
      notes: ["Arjun Mehta decides it once you approve."],
      risk: "medium",
      tool: "request_leave",
      tokenName: "VS Code",
      clientName: "Visual Studio Code",
      expiresAt: EXPIRES,
    });
    expect(askedFrom(view)).toBe("Asked from Visual Studio Code through the token “VS Code”");
    expect(askedFrom({ ...view, clientName: null })).toBe("Asked through the token “VS Code”");
    expect(mcpActionSubjectOf(changeSubject({ preview: { title: "Approve a request" } }))).toMatchObject({ rows: [], flags: [], notes: [] });
  });
});

describe("a failed decision on a change asked for over MCP", () => {
  const change = changeApproval("m1");

  it("names the token, not the asker deciding it, and counts a changed preview as stale", () => {
    const decided = new ProblemError({ type: "urn:verve:problem:approval-decided", title: "Already decided", status: 409 });
    expect(failureFor(decided, change)).toEqual({
      kind: "gone",
      message: "The change asked through “VS Code” was already decided or withdrawn, so it has left your inbox.",
    });
    const changed = new ProblemError({ type: "urn:verve:problem:preview-changed", title: "Preview changed", status: 409 });
    expect(failureFor(changed, change)).toEqual({
      kind: "stale",
      message: "The details changed since your editor asked for this, so nothing was done. Check the new details, then decide again.",
    });
    expect(mcpActionFailure(changed, "VS Code").kind).toBe("stale");
  });
});

describe("the brief of a change asked for over MCP", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("says how long it waits, and that nothing happens until it is decided", () => {
    render(<McpActionBrief subject={mcpActionSubjectOf(changeSubject())} />);
    expect(screen.getByTestId("mcp-time-left").textContent).toBe("Expires in 12 min. Nothing is done until you decide; approving carries it out at once, as you.");
  });

  it("says so once it has lapsed", () => {
    render(<McpActionBrief subject={mcpActionSubjectOf(changeSubject({ expires_at: "2026-12-24T06:30:00Z" }))} />);
    expect(screen.getByTestId("mcp-time-left").textContent).toBe("It has expired, so nothing will be done.");
  });
});

/* The inbox, with the API behind a mock. */

let waiting: Approval[] = [];

function serve() {
  api.GET.mockImplementation((path: string, init: { params: { path?: { approval_id: string }; query?: { status?: string } } }) => {
    if (path === "/approvals/{approval_id}") {
      const approval = waiting.find((item) => item.id === init.params.path?.approval_id);
      return approval ? answer({ ...approval, impact: null }) : problem("not-found", 404);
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

describe("changes asked for over MCP in the inbox", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    api.GET.mockReset();
    api.POST.mockReset();
    waiting = [changeApproval("m1"), leaveApproval("a2", "Rohan Kulkarni")];
    serve();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows the token that asked, the preview, the risk, the client and the time left", async () => {
    renderInbox();
    const card = await screen.findByTestId("approval-card");

    expect(within(card).getByRole("heading", { level: 2, name: "Asked through “VS Code”" })).toBeTruthy();
    expect(card.textContent).toContain("An editor's agent asked for this as you. Only you can decide it.");
    expect(within(card).getByTestId("approval-subject").textContent).toBe("Casual leave, Mon 28 Dec to Tue 29 Dec 2026 (2 days)");
    const brief = within(card).getByTestId("mcp-action-brief");
    expect(within(brief).getByRole("heading", { level: 3, name: "Apply for casual leave" })).toBeTruthy();
    expect(within(brief).getByTestId("preview-rows").textContent).toContain("Casual leave balance8becomes6");
    expect(within(brief).getByRole("list", { name: "Warnings" }).textContent).toBe("Rohan Kulkarni is also out on Tue 29 Dec.");
    expect(within(brief).getByRole("list", { name: "Notes" }).textContent).toBe("Arjun Mehta decides it once you approve.");
    expect(within(brief).getByTestId("risk-chip").textContent).toBe("Medium risk");
    expect(within(brief).getByTestId("mcp-asked-from").textContent).toBe("Asked from Visual Studio Code through the token “VS Code”, with request_leave.");
    expect(within(brief).getByTestId("mcp-time-left").textContent).toContain("Expires in 12 min.");
    expect(within(brief).getByRole("link", { name: "Manage your AI connections" }).getAttribute("href")).toBe("/app/settings/ai-connections");
    // The note stays with the asker's own decision, and there is nothing to edit here.
    expect(within(card).getByLabelText("Note (optional)")).toBeTruthy();
    expect(within(card).getAllByRole("button").map((button) => button.textContent)).toEqual(["Reject", "Approve"]);
    expect(within(card).queryByTestId("impact-brief")).toBeNull();
    expect(within(card).queryByTestId("agent-action-brief")).toBeNull();

    const [first] = screen.getAllByTestId("inbox-item");
    expect(first!.textContent).toContain("Asked through “VS Code”");
    expect(within(first!).getByRole("checkbox", { name: "Select the change asked through “VS Code”" })).toBeTruthy();
  });

  it("approves with A, as any request, and says which change it was", async () => {
    renderInbox();
    await screen.findByTestId("approval-card");

    act(() => {
      fireEvent.keyDown(document.body, { key: "a" });
    });

    expect((await screen.findByTestId("stamp")).getAttribute("data-decision")).toBe("approve");
    const decide = api.POST.mock.calls.filter(([path]) => path === "/approvals/{approval_id}/decide");
    expect(decide[0]?.[1]).toMatchObject({ params: { path: { approval_id: "m1" } }, body: { decision: "approve", note: null } });
    expect(await screen.findByText("Approved the change asked through “VS Code”.")).toBeTruthy();
    await waitFor(() => expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("a2"), { timeout: 2_000 });
  });
});
