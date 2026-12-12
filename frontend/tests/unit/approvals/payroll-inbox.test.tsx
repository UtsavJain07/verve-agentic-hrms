import { Suspense } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Approvals } from "@/components/approvals/approvals";
import { ViewerProvider } from "@/components/session/viewer-provider";
import { reasonOf, subjectOf } from "@/lib/approvals/format";
import { bankChangeSubjectOf, decidesInBulk, payrollRunSubjectOf } from "@/lib/approvals/subjects";
import type { Approval } from "@/lib/api/types";

import { leaveApproval, withImpact } from "../../support/approvals";
import { API_ANOMALIES, API_SUMMARY, MEERA_REF, viewerAs } from "../../support/payroll";

vi.mock("motion/react", () => import("../../support/motion"));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

function problem(slug: string, status: number, detail?: string) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status, detail }, status);
}

/** The October run's approval, waiting for a second HR user: Meera computed and submitted it. */
function payrollApproval(overrides: Partial<Approval> = {}): Approval {
  return leaveApproval("p1", "Meera Iyer", {
    subject_type: "payroll_run",
    subject_id: "run-2026-10",
    approver_rule: "hr",
    approver: null,
    version: 2,
    leave: null,
    payroll_run: {
      period: "2026-10",
      fy: "FY2026-27",
      status: "in_review",
      people: 240,
      open_anomalies: { high: 0, medium: 1, low: 1 },
      computed_by: MEERA_REF,
      submitted_by: MEERA_REF,
    },
    bank_change: null,
    ...overrides,
  });
}

/** Priya's new bank account, waiting for HR. */
function bankApproval(): Approval {
  return leaveApproval("b1", "Priya Nair", {
    subject_type: "bank_change",
    subject_id: "change-1",
    approver_rule: "hr",
    approver: null,
    leave: null,
    payroll_run: null,
    bank_change: { account_masked: "XXXXXXXX4321", reason: "Moved to a new bank", status: "pending" },
  });
}

/** The API's side: the requests waiting, everything else, and what a decision answers (null: it goes through). */
let waiting: Approval[] = [];
let everything: Approval[] = [];
let refuseDecision: Promise<unknown> | null = null;

function serve() {
  api.GET.mockImplementation((path: string, init: { params: { path?: { approval_id?: string }; query?: { status?: string } } }) => {
    switch (path) {
      case "/approvals/{approval_id}": {
        const approval = waiting.find((item) => item.id === init.params.path?.approval_id);
        if (!approval) {
          return problem("not-found", 404);
        }
        return answer(approval.subject_type === "leave_request" ? withImpact(approval) : { ...approval, impact: null });
      }
      case "/approvals":
        return answer({ items: init.params.query?.status === "pending" ? waiting : everything, next_cursor: null });
      case "/payroll/runs/{run_id}/summary":
        return answer(API_SUMMARY);
      case "/payroll/runs/{run_id}/anomalies":
        return answer(API_ANOMALIES.filter((item) => item.status === "open" && item.severity !== "high"));
      default:
        return problem("not-found", 404);
    }
  });
  api.POST.mockImplementation((path: string, init: { params?: { path: { approval_id: string } }; body: { decision: string; items?: { id: string }[] } }) => {
    if (path === "/approvals/decide") {
      const ids = init.body.items?.map((item) => item.id) ?? [];
      const decided = waiting.filter((item) => ids.includes(item.id));
      waiting = waiting.filter((item) => !ids.includes(item.id));
      return answer({
        results: decided.map((item) => ({ id: item.id, status: 200, approval: { ...item, status: "approved" }, problem_type: null, detail: null })),
        succeeded: decided.length,
        failed: 0,
      });
    }
    if (refuseDecision) {
      return refuseDecision;
    }
    const id = init.params!.path.approval_id;
    const approval = waiting.find((item) => item.id === id)!;
    waiting = waiting.filter((item) => item.id !== id);
    return answer({ ...approval, status: init.body.decision === "approve" ? "approved" : "rejected", version: approval.version + 1 });
  });
}

/** Renders the inbox for Rohan (HR, who did not prepare the run), and lets the viewer promise settle. */
async function renderApprovals() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    render(
      <ViewerProvider viewer={Promise.resolve(viewerAs("hr"))}>
        <QueryClientProvider client={client}>
          <Suspense fallback={<p>Loading</p>}>
            <Approvals />
          </Suspense>
        </QueryClientProvider>
      </ViewerProvider>,
    );
  });
}

async function topCard(): Promise<HTMLElement> {
  return screen.findByTestId("approval-card");
}

function press(key: string) {
  act(() => {
    fireEvent.keyDown(document.body, { key });
  });
}

function decideCalls() {
  return api.POST.mock.calls.filter(([path]) => path === "/approvals/{approval_id}/decide");
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  waiting = [payrollApproval(), leaveApproval("a2", "Kabir Shah"), leaveApproval("a3", "Arjun Mehta")];
  everything = [];
  refuseDecision = null;
  serve();
});

describe("payroll and bank approvals in words", () => {
  it("name the month or the new account, and give a bank change's reason", () => {
    expect(subjectOf(payrollApproval())).toBe("Payroll for October 2026");
    expect(reasonOf(payrollApproval())).toBeNull();
    expect(subjectOf(bankApproval())).toBe("New bank account XXXXXXXX4321");
    expect(reasonOf(bankApproval())).toBe("Moved to a new bank");
  });

  it("read the run and its preparers from the subject", () => {
    const approval = payrollApproval();
    expect(payrollRunSubjectOf({ subject_id: approval.subject_id, payroll_run: approval.payroll_run! })).toEqual({
      runId: "run-2026-10",
      period: "2026-10",
      employees: 240,
      computedBy: "Meera Iyer",
      submittedBy: "Meera Iyer",
      openAnomalies: { high: 0, medium: 1, low: 1 },
    });
    expect(bankChangeSubjectOf(bankApproval().bank_change!)).toEqual({ accountMasked: "XXXXXXXX4321", reason: "Moved to a new bank" });
  });

  it("keep payroll runs out of bulk decisions", () => {
    expect(decidesInBulk(payrollApproval())).toBe(false);
    expect(decidesInBulk(bankApproval())).toBe(true);
    expect(decidesInBulk(leaveApproval("a1", "Priya Nair"))).toBe(true);
  });
});

describe("a payroll run in the inbox", () => {
  it("shows the month, its people, who prepared it, what is open and HR's totals", async () => {
    await renderApprovals();
    const card = await topCard();
    expect(card.getAttribute("data-approval-id")).toBe("p1");
    expect(within(card).getByTestId("approval-subject").textContent).toBe("Payroll for October 2026");
    const brief = await within(card).findByTestId("payroll-run-brief");
    expect(within(brief).getByText("Meera Iyer computed and submitted it")).toBeTruthy();
    expect(within(brief).getByRole("link", { name: "Open the run" }).getAttribute("href")).toBe("/app/payroll/runs/run-2026-10");
    expect(within(await within(brief).findByTestId("run-totals")).getByText("₹2,27,50,000")).toBeTruthy();
    const summaries = api.GET.mock.calls.filter(([path]) => path === "/payroll/runs/{run_id}/summary");
    expect(summaries.map(([, init]) => init.params.path.run_id)).toEqual(["run-2026-10"]);
  });

  it("opens the finalize dialog on A instead of approving, and keys are not commands while it is open", async () => {
    await renderApprovals();
    await topCard();
    press("a");
    const dialog = await screen.findByTestId("finalize-dialog");
    expect(within(dialog).getByRole("heading", { name: "Finalize October 2026" })).toBeTruthy();
    expect(within(dialog).getByTestId("four-eyes").textContent).toBe(
      "Meera Iyer computed and submitted this run; another HR user must finalize it. You did neither, so you can.",
    );
    expect((await within(dialog).findByTestId("finalize-anomalies")).textContent).toContain("These 2 anomalies go out with the run as they are");
    expect(decideCalls()).toHaveLength(0);

    press("j");
    expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("p1");

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByTestId("finalize-dialog")).toBeNull());
    expect(decideCalls()).toHaveLength(0);
    expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("p1");
    expect(screen.getByTestId("inbox-count").getAttribute("data-count")).toBe("3");
  });

  it("finalizes once the month is typed: the approval is approved with its version and the card's note, then the card leaves", async () => {
    await renderApprovals();
    const card = await topCard();
    fireEvent.change(within(card).getByLabelText("Note to Meera (optional)"), { target: { value: "Checked against last month." } });
    fireEvent.click(within(card).getByRole("button", { name: "Approve" }));

    const dialog = await screen.findByTestId("finalize-dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Finalize October 2026" }));
    expect(await within(dialog).findByText("Type October 2026 to finalize this run.")).toBeTruthy();
    expect(decideCalls()).toHaveLength(0);
    fireEvent.change(within(dialog).getByLabelText("Type October 2026 to confirm"), { target: { value: "October 2026" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Finalize October 2026" }));

    await waitFor(() => expect(decideCalls()).toHaveLength(1));
    expect(decideCalls()[0]![1]).toEqual({
      params: { path: { approval_id: "p1" }, header: { "If-Match": '"2"' } },
      body: { decision: "approve", note: "Checked against last month." },
    });
    expect((await within(dialog).findByTestId("stamp")).getAttribute("data-decision")).toBe("finalize");
    expect(screen.getByText("Finalized: Payroll for October 2026.")).toBeTruthy();

    await waitFor(() => expect(screen.queryByTestId("finalize-dialog")).toBeNull(), { timeout: 3_000 });
    await waitFor(() => expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("a2"), { timeout: 3_000 });
    await waitFor(() => expect(screen.getByTestId("inbox-count").getAttribute("data-count")).toBe("2"));
  });

  it("says in the dialog why a finalize was refused, and keeps the card", async () => {
    refuseDecision = problem("open-anomalies", 409, "1 high anomaly is open.");
    await renderApprovals();
    await topCard();
    press("a");
    const dialog = await screen.findByTestId("finalize-dialog");
    fireEvent.change(within(dialog).getByLabelText("Type October 2026 to confirm"), { target: { value: "October 2026" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Finalize October 2026" }));

    expect((await within(dialog).findByRole("alert")).textContent).toBe("Some checks still need a look. 1 high anomaly is open.");
    expect(within(dialog).queryByTestId("stamp")).toBeNull();
    expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("p1");
  });

  it("is decided on its own: it has no checkbox, and Select all leaves it out", async () => {
    await renderApprovals();
    await topCard();
    const [payroll] = screen.getAllByTestId("inbox-item");
    expect(payroll?.getAttribute("data-approval-id")).toBe("p1");
    expect(within(payroll!).queryByRole("checkbox")).toBeNull();
    expect(within(payroll!).getByText("Payroll for October 2026")).toBeTruthy();

    fireEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
    fireEvent.click(screen.getByRole("button", { name: "Approve 2 requests" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Approve 2 requests?" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Approve 2 requests" }));

    await waitFor(() => expect(screen.getAllByTestId("inbox-item")).toHaveLength(1));
    expect(api.POST).toHaveBeenCalledWith("/approvals/decide", {
      body: {
        decision: "approve",
        note: null,
        items: [
          { id: "a2", version: 1 },
          { id: "a3", version: 1 },
        ],
      },
    });
    expect(screen.getByTestId("approval-card").getAttribute("data-approval-id")).toBe("p1");
  });

  it("names the month in the history", async () => {
    everything = [payrollApproval({ id: "h1", status: "approved", decided_at: "2026-11-01T05:00:00Z" })];
    await renderApprovals();
    await topCard();
    fireEvent.mouseDown(screen.getByRole("tab", { name: "History" }));
    const [row] = await screen.findAllByTestId("history-item");
    expect(row?.textContent).toContain("Payroll for October 2026");
  });
});

describe("a bank change in the inbox", () => {
  beforeEach(() => {
    waiting = [bankApproval(), leaveApproval("a2", "Kabir Shah")];
  });

  it("shows the new account masked and the reason, and is approved at once", async () => {
    await renderApprovals();
    const card = await topCard();
    expect(within(card).getByTestId("approval-subject").textContent).toBe("New bank account XXXXXXXX4321");
    expect(within(card).getByText("“Moved to a new bank”")).toBeTruthy();
    expect(within(card).getByTestId("bank-change-brief").textContent).toContain("XXXXXXXX4321");

    press("a");
    expect((await screen.findByTestId("stamp")).getAttribute("data-decision")).toBe("approve");
    expect(screen.queryByTestId("finalize-dialog")).toBeNull();
    expect(decideCalls()[0]![1]).toEqual({ params: { path: { approval_id: "b1" }, header: { "If-Match": '"1"' } }, body: { decision: "approve", note: null } });
  });
});
