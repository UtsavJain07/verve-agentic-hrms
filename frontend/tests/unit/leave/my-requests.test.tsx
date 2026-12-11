import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MyRequests } from "@/components/leave/my-requests";
import type { LeaveRequest } from "@/lib/api/types";
import type { ApiClock } from "@/lib/time/queries";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

const CASUAL = { id: "type-cl", code: "CL", name: "Casual leave" };

function request(id: string, overrides: Partial<LeaveRequest>): LeaveRequest {
  return {
    id,
    code: `LV-${id}`,
    employee: { id: "emp-priya", name: "Priya Nair" } as LeaveRequest["employee"],
    leave_type: CASUAL,
    start_date: "2026-12-21",
    end_date: "2026-12-22",
    start_half: "first",
    end_half: "second",
    days: "2.0",
    reason: "Family visit",
    status: "pending",
    decided_at: null,
    approval_id: null,
    created_at: "2026-12-01T04:30:00Z",
    version: 1,
    ...overrides,
  };
}

/* Today is Thursday 10 December 2026, in the afternoon. */
const WAITING = request("0001", {});
const UNDER_WAY = request("0002", { start_date: "2026-12-09", end_date: "2026-12-11", days: "3.0", status: "approved" });
const CALLED_OFF = request("0003", { start_date: "2026-12-01", end_date: "2026-12-02", status: "cancelled" });

/** The API's clock, set so that "now" is 15:30 on the 10th in the office. */
function afternoonOfTheTenth(): ApiClock {
  return { today: "2026-12-10", timeZone: "UTC", offsetMs: Date.parse("2026-12-10T15:30:00Z") - Date.now() };
}

function renderRequests() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MyRequests clock={afternoonOfTheTenth()} holidays={new Map()} />
    </QueryClientProvider>,
  );
}

async function rowOf(leave: LeaveRequest): Promise<HTMLElement> {
  const rows = await screen.findAllByTestId("leave-request");
  const row = rows.find((item) => item.dataset.code === leave.code);
  if (!row) {
    throw new Error(`no row for ${leave.code}`);
  }
  return row;
}

function listReads(): number {
  return api.GET.mock.calls.filter(([path]) => path === "/leave/requests").length;
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  toast.success.mockReset();
  api.GET.mockImplementation(() => answer({ items: [WAITING, UNDER_WAY, CALLED_OFF], next_cursor: null }));
  api.POST.mockImplementation(() => answer({}));
});

describe("MyRequests", () => {
  it("offers each request only what can still be done with it", async () => {
    renderRequests();

    const waiting = await rowOf(WAITING);
    expect(waiting.dataset.status).toBe("pending");
    expect(within(waiting).getByRole("button").getAttribute("aria-label")).toMatch(/^Cancel: Casual leave/);

    const underWay = await rowOf(UNDER_WAY);
    expect(within(underWay).getByRole("button").getAttribute("aria-label")).toMatch(/^Withdraw the rest: Casual leave/);

    const calledOff = await rowOf(CALLED_OFF);
    expect(within(calledOff).queryByRole("button")).toBeNull();
  });

  it("cancels a waiting request once confirmed, then reads the list again", async () => {
    renderRequests();
    fireEvent.click(within(await rowOf(WAITING)).getByRole("button"));

    const dialog = await screen.findByRole("alertdialog", { name: "Cancel this leave?" });
    expect(dialog.textContent).toContain("your approver no longer sees it");
    const readsBefore = listReads();
    fireEvent.click(within(dialog).getByRole("button", { name: "Yes, cancel it" }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Leave cancelled."));
    expect(api.POST).toHaveBeenCalledWith("/leave/requests/{request_id}/cancel", { params: { path: { request_id: WAITING.id } } });
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    await waitFor(() => expect(listReads()).toBeGreaterThan(readsBefore));
  });

  it("withdraws the days still to come of leave that has started", async () => {
    renderRequests();
    fireEvent.click(within(await rowOf(UNDER_WAY)).getByRole("button"));

    const dialog = await screen.findByRole("alertdialog", { name: "Come back early?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Yes, withdraw the rest" }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("The rest of your leave was withdrawn."));
    expect(api.POST).toHaveBeenCalledWith("/leave/requests/{request_id}/withdraw", { params: { path: { request_id: UNDER_WAY.id } } });
  });

  it("keeps the dialog open and says why when the API refuses", async () => {
    api.POST.mockImplementation(() =>
      answer({ type: "urn:verve:problem:leave-not-cancellable", title: "Leave not cancellable", status: 409, detail: "It has already started." }, 409),
    );
    renderRequests();
    fireEvent.click(within(await rowOf(WAITING)).getByRole("button"));
    const dialog = await screen.findByRole("alertdialog", { name: "Cancel this leave?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Yes, cancel it" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toContain("This leave can no longer be changed that way");
    expect(alert.textContent).toContain("It has already started.");
    expect(toast.success).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole("button", { name: "Keep it" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });

  it("says so when there are no requests yet", async () => {
    api.GET.mockImplementation(() => answer({ items: [], next_cursor: null }));
    renderRequests();
    expect(await screen.findByText("No requests yet. When you apply for leave, it shows up here.")).toBeTruthy();
  });
});
