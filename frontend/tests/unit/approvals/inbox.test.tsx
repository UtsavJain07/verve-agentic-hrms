import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Approvals } from "@/components/approvals/approvals";
import type { Approval } from "@/lib/api/types";

import { leaveApproval, withImpact } from "../../support/approvals";

vi.mock("motion/react", () => import("../../support/motion"));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

/** What openapi-fetch resolves to: data on success, a problem document on failure. */
function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

function problem(slug: string, status: number) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status }, status);
}

/** The API's side: the requests waiting, oldest first. */
let waiting: Approval[] = [];
/** Everything else the person may see, newest first, as the history tab asks for it. */
let everything: Approval[] = [];

function serveApprovals() {
  api.GET.mockImplementation((path: string, init: { params: { path?: { approval_id: string }; query?: { status?: string } } }) => {
    if (path === "/approvals/{approval_id}") {
      const approval = waiting.find((item) => item.id === init.params.path?.approval_id);
      return approval ? answer(withImpact(approval)) : problem("not-found", 404);
    }
    if (init.params.query?.status === "pending") {
      return answer({ items: waiting, next_cursor: null });
    }
    return answer({ items: everything, next_cursor: null });
  });
  api.POST.mockImplementation((path: string, init: { params?: { path: { approval_id: string } }; body: { decision: string } }) => {
    if (path === "/approvals/decide") {
      const ids = (init.body as unknown as { items: { id: string }[] }).items.map((item) => item.id);
      const decided = waiting.filter((item) => ids.includes(item.id));
      waiting = waiting.filter((item) => !ids.includes(item.id));
      return answer({
        results: decided.map((item) => ({ id: item.id, status: 200, approval: { ...item, status: "approved" }, problem_type: null, detail: null })),
        succeeded: decided.length,
        failed: 0,
      });
    }
    const id = init.params!.path.approval_id;
    const approval = waiting.find((item) => item.id === id)!;
    waiting = waiting.filter((item) => item.id !== id);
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

async function topCard(): Promise<HTMLElement> {
  return screen.findByTestId("approval-card");
}

function press(key: string, target: Element = document.body) {
  act(() => {
    fireEvent.keyDown(target, { key });
  });
}

function decideCalls() {
  return api.POST.mock.calls.filter(([path]) => path === "/approvals/{approval_id}/decide");
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  waiting = [leaveApproval("a1", "Priya Nair"), leaveApproval("a2", "Kabir Shah"), leaveApproval("a3", "Meera Iyer", { version: 4 })];
  everything = [];
  serveApprovals();
});

describe("the approvals inbox", () => {
  it("shows the oldest request on top with its impact brief, the count and the keys", async () => {
    renderInbox();
    const card = await topCard();

    expect(card.getAttribute("data-approval-id")).toBe("a1");
    expect(within(card).getByRole("heading", { name: "Priya Nair" })).toBeTruthy();
    expect(within(card).getByText("Casual leave, Mon 14 Dec to Tue 15 Dec (2 days)")).toBeTruthy();
    expect((await within(card).findByTestId("impact-brief")).textContent).toContain("60%");
    expect(screen.getByTestId("inbox-count").getAttribute("data-count")).toBe("3");
    expect(screen.getByTestId("keyboard-hint").textContent).toContain("Keys:AapproveRrejectJnextKprevious");
    expect(screen.getAllByTestId("inbox-item")).toHaveLength(3);
  });

  it("moves through the stack with J and K, stopping at the ends", async () => {
    renderInbox();
    await topCard();

    press("j");
    expect((await topCard()).getAttribute("data-approval-id")).toBe("a2");
    press("j");
    press("j");
    expect((await topCard()).getAttribute("data-approval-id")).toBe("a3");
    press("k");
    expect((await topCard()).getAttribute("data-approval-id")).toBe("a2");
  });

  it("approves with A: the stamp lands, then the card leaves and the counter ticks down", async () => {
    renderInbox();
    await topCard();

    press("a");

    const stamp = await screen.findByTestId("stamp");
    expect(stamp.getAttribute("data-decision")).toBe("approve");
    expect(decideCalls()[0]).toEqual([
      "/approvals/{approval_id}/decide",
      { params: { path: { approval_id: "a1" }, header: { "If-Match": '"1"' } }, body: { decision: "approve", note: null } },
    ]);
    // The stamp is seen before the card goes: the counter has not moved yet.
    expect(screen.getByTestId("inbox-count").getAttribute("data-count")).toBe("3");

    await waitFor(() => expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("a2"), { timeout: 2_000 });
    await waitFor(() => expect(screen.getByTestId("inbox-count").getAttribute("data-count")).toBe("2"));
    expect(screen.queryByTestId("stamp")).toBeNull();
    expect(screen.getByText("Approved Priya Nair's request.")).toBeTruthy();
  });

  it("sends the note with a rejection, and letters typed in the note are never commands", async () => {
    renderInbox();
    const card = await topCard();
    const note = within(card).getByLabelText("Note to Priya (optional)");

    fireEvent.change(note, { target: { value: "Please pick dates after the release" } });
    press("a", note);
    press("r", note);
    expect(decideCalls()).toHaveLength(0);

    fireEvent.click(within(card).getByRole("button", { name: "Reject" }));
    await screen.findByTestId("stamp");
    expect(decideCalls()[0]?.[1]).toMatchObject({ body: { decision: "reject", note: "Please pick dates after the release" } });
  });

  it("decides against the newest version it has read", async () => {
    renderInbox();
    await topCard();
    press("j");
    press("j");
    const card = await topCard();
    expect(card.getAttribute("data-approval-id")).toBe("a3");

    fireEvent.click(within(card).getByRole("button", { name: "Approve" }));
    await screen.findByTestId("stamp");
    expect(decideCalls()[0]?.[1]).toMatchObject({ params: { header: { "If-Match": '"4"' } } });
  });

  it("reloads a request that changed while it was being read, and says so", async () => {
    renderInbox();
    const card = await topCard();
    await within(card).findByTestId("impact-brief");
    const detailReads = () => api.GET.mock.calls.filter(([path, init]) => path === "/approvals/{approval_id}" && init.params.path.approval_id === "a1").length;
    const readsBefore = detailReads();
    api.POST.mockImplementationOnce(() => problem("precondition-failed", 412));

    fireEvent.click(within(card).getByRole("button", { name: "Approve" }));

    expect((await screen.findByTestId("inbox-notice")).textContent).toContain("Priya Nair's request changed while you were reading it. The card now shows the latest version: check it and decide again.");
    await waitFor(() => expect(detailReads()).toBeGreaterThan(readsBefore));
    expect(screen.queryByTestId("stamp")).toBeNull();
    expect((within(await topCard()).getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("drops a request someone else decided first", async () => {
    renderInbox();
    const card = await topCard();
    api.POST.mockImplementationOnce(() => {
      waiting = waiting.filter((item) => item.id !== "a1");
      return problem("approval-decided", 409);
    });

    fireEvent.click(within(card).getByRole("button", { name: "Approve" }));

    expect((await screen.findByTestId("inbox-notice")).textContent).toContain("Priya Nair's request was already decided or withdrawn, so it has left your inbox.");
    await waitFor(() => expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("a2"));
    expect(screen.getByTestId("inbox-count").getAttribute("data-count")).toBe("2");
  });

  it("approves several ticked requests at once, after asking", async () => {
    renderInbox();
    await topCard();

    fireEvent.click(screen.getByRole("checkbox", { name: "Select Priya Nair's request" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Kabir Shah's request" }));
    fireEvent.click(screen.getByRole("button", { name: "Approve 2 requests" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Approve 2 requests?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Approve 2 requests" }));

    await waitFor(() => expect(screen.getAllByTestId("inbox-item")).toHaveLength(1));
    expect(api.POST).toHaveBeenCalledWith("/approvals/decide", {
      body: { decision: "approve", note: null, items: [{ id: "a1", version: 1 }, { id: "a2", version: 1 }] },
    });
    expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("a3");
    expect(screen.getByText("Approved 2 requests.")).toBeTruthy();
  });

  it("says when nothing is waiting", async () => {
    waiting = [];
    renderInbox();
    expect((await screen.findByTestId("inbox-empty")).textContent).toContain("Nothing waiting for you");
    expect(screen.getByTestId("inbox-count").getAttribute("data-count")).toBe("0");
  });
});

describe("the approvals history", () => {
  it("lists what has been decided, with the notes, and leaves out what still waits", async () => {
    everything = [
      leaveApproval("h1", "Rohan Gupta", { status: "approved", decided_at: "2026-12-09T05:00:00Z", decision_note: "Enjoy the break" }),
      leaveApproval("a1", "Priya Nair"),
      leaveApproval("h2", "Kabir Shah", { status: "rejected", decided_at: "2026-12-08T05:00:00Z" }),
    ];
    renderInbox();
    await topCard();

    // Radix tabs switch on the mouse press, as a browser's would.
    fireEvent.mouseDown(screen.getByRole("tab", { name: "History" }));

    const rows = await screen.findAllByTestId("history-item");
    expect(rows).toHaveLength(2);
    expect(rows[0]?.textContent).toContain("Rohan Gupta");
    expect(rows[0]?.textContent).toContain("Approved");
    expect(rows[0]?.textContent).toContain("Note: Enjoy the break");
    expect(rows[1]?.textContent).toContain("Kabir Shah");
    expect(rows[1]?.textContent).toContain("Rejected");
    // The inbox stays mounted behind the tab, so a note in progress survives the look.
    expect(screen.getByTestId("approval-card")).toBeTruthy();
  });

  it("says so when nothing has been decided yet", async () => {
    everything = [leaveApproval("a1", "Priya Nair")];
    renderInbox();
    await topCard();

    fireEvent.mouseDown(screen.getByRole("tab", { name: "History" }));

    expect(await screen.findByText("No decisions yet.")).toBeTruthy();
  });
});
