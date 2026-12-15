import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApprovalCard } from "@/components/copilot/approval-card";
import type { ActionCard } from "@/lib/copilot/events";

import { ACTION_ID, RUN_ID, SECOND_ACTION_ID, json, leaveCard, regularisationCard, run } from "../../support/copilot";
import { fakeApi, problemResponse, testQueryClient, type FakeApi } from "../../support/talent";

vi.mock("motion/react", () => import("../../support/motion"));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

const DECISIONS = new RegExp(`^/copilot/runs/${RUN_ID}/decisions$`);

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  api.on("GET", /^\/leave\/types$/, () =>
    json([
      { code: "CL", name: "Casual leave", active: true },
      { code: "EL", name: "Earned leave", active: true },
    ]),
  );
});

interface Rendered {
  onDecided: ReturnType<typeof vi.fn>;
  onStale: ReturnType<typeof vi.fn>;
}

function renderCard(cards: ActionCard[], waiting = true): Rendered {
  const onDecided = vi.fn();
  const onStale = vi.fn();
  render(
    <QueryClientProvider client={testQueryClient()}>
      <ApprovalCard runId={RUN_ID} cards={cards} waiting={waiting} argsOf={(card) => card.args} onDecided={onDecided} onStale={onStale} />
    </QueryClientProvider>,
  );
  return { onDecided, onStale };
}

async function sentDecisions(): Promise<unknown> {
  await waitFor(() => expect(api.sent("POST", DECISIONS)).toHaveLength(1));
  return api.sent("POST", DECISIONS)[0]!.json();
}

describe("the approval card", () => {
  it("shows the proposal: who proposed it, what changes, its risk in words and when it expires", () => {
    renderCard([leaveCard()]);
    const card = screen.getByRole("region", { name: "Your approval is needed" });
    expect(card.textContent).toContain("Proposed by Vera");
    expect(card.textContent).toContain("Nothing changes until you approve.");
    expect(card.textContent).toMatch(/Decide by \w{3} \d{1,2} \w{3}, \d{2}:\d{2}; after that it expires\./);
    const action = within(card).getByRole("article", { name: "Casual leave, Thu 29 Oct – Fri 30 Oct 2026, 2 days" });
    expect(within(action).getByTestId("risk-chip").textContent).toBe("Low risk");
    expect(action.textContent).toContain("Casual leave balance");
    expect(action.textContent).toContain("from 8 days");
    expect(action.textContent).toContain("to 6 days");
    expect(action.textContent).toContain("Your manager, Arjun Mehta, decides on it.");
    expect(within(action).getByTestId("approval-status").textContent).toBe("Waiting for your decision");
    for (const name of ["Reject", "Edit", "Approve"]) {
      expect(within(action).getByRole("button", { name })).toBeTruthy();
    }
  });

  it("approves a single change with one press, with the digest of the preview shown, and lands the stamp", async () => {
    api.on("POST", DECISIONS, () => json(run({ status: "running" })));
    const { onDecided } = renderCard([leaveCard()]);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    expect(await sentDecisions()).toEqual({ decisions: [{ action_id: ACTION_ID, decision: "approve", preview_sha256: "a".repeat(64) }] });
    const stamp = await screen.findByTestId("stamp");
    expect(stamp.dataset.decision).toBe("approve");
    expect(screen.getByTestId("approval-status").textContent).toBe("Approved");
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(onDecided).toHaveBeenCalledTimes(1);
  });

  it("rejects with a rejected stamp", async () => {
    api.on("POST", DECISIONS, () => json(run({ status: "running" })));
    renderCard([leaveCard()]);
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(await sentDecisions()).toMatchObject({ decisions: [{ decision: "reject" }] });
    expect((await screen.findByTestId("stamp")).dataset.decision).toBe("reject");
    expect(screen.getByTestId("approval-status").textContent).toBe("Rejected: nothing was changed");
  });

  it("edits before approving: checked in the browser first, then sent with the edited arguments", async () => {
    api.on("POST", DECISIONS, () => json(run({ status: "running" })));
    renderCard([leaveCard()]);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Edit before approving" });
    await waitFor(() => expect(within(form).getByRole("option", { name: "Earned leave (EL)" })).toBeTruthy());
    expect((within(form).getByLabelText("First day") as HTMLInputElement).value).toBe("2026-10-29");

    fireEvent.change(within(form).getByLabelText("Last day"), { target: { value: "2026-10-28" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save and approve" }));
    expect(form.textContent).toContain("The last day comes on or after the first day.");
    expect(api.sent("POST", DECISIONS)).toHaveLength(0);

    fireEvent.change(within(form).getByLabelText("Last day"), { target: { value: "2026-10-29" } });
    fireEvent.change(within(form).getByLabelText("Leave type"), { target: { value: "EL" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save and approve" }));
    expect(await sentDecisions()).toEqual({
      decisions: [
        {
          action_id: ACTION_ID,
          decision: "edit",
          preview_sha256: "a".repeat(64),
          args: { leave_type: "EL", start: "2026-10-29", end: "2026-10-29", reason: "Family visit" },
        },
      ],
    });
    expect((await screen.findByTestId("stamp")).dataset.decision).toBe("approve");
  });

  it("shows the API's objections to an edit on their fields", async () => {
    api.on("POST", DECISIONS, () =>
      new Response(
        JSON.stringify({
          type: "urn:verve:problem:action-args-invalid",
          title: "Invalid",
          status: 422,
          errors: [{ pointer: "/body/decisions/0/args/end", detail: "The last day falls on a holiday." }],
        }),
        { status: 422, headers: { "content-type": "application/problem+json" } },
      ),
    );
    renderCard([leaveCard()]);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    const form = await screen.findByRole("form", { name: "Edit before approving" });
    await waitFor(() => expect(form.textContent).toContain("The last day falls on a holiday."));
    expect(screen.getByRole("alert").textContent).toContain("Your edit needs another look.");
    await waitFor(() => expect(document.activeElement?.getAttribute("name")).toBe("end"));
  });

  it("says when the preview changed meanwhile, and lets the asker decide again", async () => {
    api.on("POST", DECISIONS, () => problemResponse(409, "preview-changed"));
    renderCard([leaveCard()]);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    const notice = await screen.findByTestId("preview-changed");
    expect(notice.textContent).toBe("Something changed since you looked. Check it again.");
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
    expect(screen.queryByTestId("stamp")).toBeNull();
  });

  it("reads the run again when it moved on without this card", async () => {
    api.on("POST", DECISIONS, () => problemResponse(409, "run-not-waiting"));
    const { onStale } = renderCard([leaveCard()]);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(onStale).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("alert").textContent).toContain("This proposal is no longer waiting.");
  });

  it("decides a batch together: each change picked, then sent; or all approved at once", async () => {
    api.on("POST", DECISIONS, () => json(run({ status: "running" })));
    renderCard([leaveCard(), regularisationCard()]);
    const send = screen.getByRole("button", { name: "Send decisions" });
    expect(send.hasAttribute("disabled")).toBe(true);

    const [leave, correction] = screen.getAllByTestId("approval-action");
    fireEvent.click(within(leave!).getByRole("button", { name: "Approve" }));
    expect(within(leave!).getByRole("button", { name: "Approve" }).getAttribute("aria-pressed")).toBe("true");
    expect(api.sent("POST", DECISIONS)).toHaveLength(0);
    fireEvent.click(within(correction!).getByRole("button", { name: "Reject" }));
    expect(within(correction!).getByTestId("risk-chip").textContent).toBe("Medium risk");
    expect(correction!.textContent).toContain("Missing punch");

    fireEvent.click(send);
    expect(await sentDecisions()).toEqual({
      decisions: [
        { action_id: ACTION_ID, decision: "approve", preview_sha256: "a".repeat(64) },
        { action_id: SECOND_ACTION_ID, decision: "reject", preview_sha256: "b".repeat(64) },
      ],
    });
    await waitFor(() => expect(screen.getAllByTestId("stamp").map((stamp) => stamp.dataset.decision)).toEqual(["approve", "reject"]));
  });

  it("approves a whole batch with Approve all", async () => {
    api.on("POST", DECISIONS, () => json(run({ status: "running" })));
    renderCard([leaveCard(), regularisationCard()]);
    fireEvent.click(screen.getByRole("button", { name: "Approve all" }));
    expect(await sentDecisions()).toMatchObject({ decisions: [{ decision: "approve" }, { decision: "approve" }] });
  });

  it("shows a decided proposal as it ended: the record made, whose approval it waits for, and its stamp", () => {
    renderCard(
      [leaveCard({ status: "executed", result: { action_id: ACTION_ID, tool: "request_leave", ok: true, code: "LV-0042", link: "/app/leave", approver: "Arjun Mehta" } })],
      false,
    );
    expect(screen.getByRole("region", { name: "Your decision" })).toBeTruthy();
    const status = screen.getByTestId("approval-status");
    expect(status.textContent).toBe("Done: LV-0042, waiting for Arjun Mehta’s approval · Open");
    expect(within(status).getByRole("link", { name: "Open" }).getAttribute("href")).toBe("/app/leave");
    expect(screen.getByTestId("stamp").dataset.decision).toBe("approve");
    expect(screen.queryByRole("button")).toBeNull();
  });
});
