import { createRef } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ApplyDrawer from "@/components/leave/apply-drawer";
import type { Balance, Holiday, LeavePreview, LeaveRange } from "@/lib/api/types";
import { formatDayLong } from "@/lib/time/calendar";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

const TODAY = "2026-12-10";

const CASUAL: Balance = {
  leave_type_id: "type-cl",
  code: "CL",
  name: "Casual leave",
  annual_quota: "12.00",
  paid: true,
  balance: "8.00",
  pending: "0.00",
  available: "8.00",
  accrued_this_year: "12.00",
  used_this_year: "4.00",
};

const CHRISTMAS = { date: "2026-12-25", name: "Christmas", optional: false } as Holiday;

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** The preview the API works out: two working days unless the test says otherwise. */
let previewFor: (range: LeaveRange) => Partial<LeavePreview> = () => ({});

function preview(range: LeaveRange): LeavePreview {
  return {
    days: "2.00",
    working_dates: [range.start_date, range.end_date],
    half_dates: [],
    holidays_skipped: [],
    weekends_skipped: [],
    balance_before: "8.00",
    pending_days: "0.00",
    balance_after: "6.00",
    overlaps_own: [],
    team_out: [],
    flags: [],
    can_apply: true,
    ...previewFor(range),
  } as LeavePreview;
}

function previewCalls(): LeaveRange[] {
  return api.POST.mock.calls.filter(([path]) => path === "/leave/requests/preview").map(([, init]) => init.body as LeaveRange);
}

function renderDrawer() {
  const onClose = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ApplyDrawer today={TODAY} holidays={new Map([[CHRISTMAS.date, CHRISTMAS]])} balances={[CASUAL]} onClose={onClose} returnFocus={createRef()} />
    </QueryClientProvider>,
  );
  const dialog = screen.getByRole("dialog", { name: "Apply for leave" });
  const day = (date: string) => within(dialog).getByRole("button", { name: new RegExp(`^${formatDayLong(date)}`) });
  const send = () => within(dialog).getByTestId("send-leave-request") as HTMLButtonElement;
  return { dialog, day, send, onClose };
}

beforeEach(() => {
  previewFor = () => ({});
  api.GET.mockImplementation((path: string) =>
    path === "/leave/types"
      ? answer([{ id: "type-cl", code: "CL", name: "Casual leave", active: true, annual_quota: "12.00", half_day_allowed: true }])
      : answer(null, 404),
  );
  api.POST.mockImplementation((path: string, init: { body: LeaveRange & { reason?: string } }) => {
    if (path === "/leave/requests/preview") {
      return answer(preview(init.body));
    }
    return answer({ ...init.body, id: "req-1", days: "2.00", status: "pending" }, 201);
  });
});

describe("the apply drawer", () => {
  it("previews the picked dates once they settle, and only then lets them be sent", async () => {
    const { day, send } = renderDrawer();
    expect(send().disabled).toBe(true);

    fireEvent.click(day("2026-12-14"));
    fireEvent.click(day("2026-12-15"));

    await waitFor(() => expect(send().textContent).toBe("Send request (2 days)"));
    expect(send().disabled).toBe(false);
    // Both picks came within the debounce: one preview, for the final range.
    expect(previewCalls()).toEqual([{ leave_type_id: "type-cl", start_date: "2026-12-14", end_date: "2026-12-15", start_half: "first", end_half: "second" }]);
    expect(screen.getByTestId("preview-days").textContent).toBe("2");
  });

  it("greys weekends and holidays, which cannot be picked", () => {
    const { day } = renderDrawer();
    expect(day("2026-12-12").getAttribute("aria-label")).toBe("Saturday 12 December 2026, weekend");
    expect(day("2026-12-25").getAttribute("aria-label")).toBe("Friday 25 December 2026, holiday: Christmas");
    fireEvent.click(day("2026-12-12"));
    expect(screen.getByText("pick the first day")).toBeTruthy();
  });

  it("offers half days for a single day and sends the chosen half", async () => {
    const { dialog, day } = renderDrawer();
    fireEvent.click(day("2026-12-14"));
    fireEvent.click(within(dialog).getByRole("radio", { name: "Afternoon" }));

    await waitFor(() => expect(previewCalls().at(-1)).toMatchObject({ start_date: "2026-12-14", end_date: "2026-12-14", start_half: "second", end_half: "second" }));
  });

  it("explains what stops a request and keeps it from being sent", async () => {
    previewFor = () => ({ flags: ["overlaps_own"], can_apply: false });
    const { day, send } = renderDrawer();
    fireEvent.click(day("2026-12-14"));

    const blocking = await screen.findByTestId("preview-blocking");
    expect(blocking.textContent).toBe("You already have leave on some of these days.");
    expect(send().disabled).toBe(true);
  });

  it("asks for a reason before sending, then sends once with an idempotency key", async () => {
    const { dialog, day, send, onClose } = renderDrawer();
    fireEvent.click(day("2026-12-14"));
    fireEvent.click(day("2026-12-15"));
    await waitFor(() => expect(send().disabled).toBe(false));

    fireEvent.click(send());
    expect(await within(dialog).findByText("Add a short reason for your approver.")).toBeTruthy();
    expect(api.POST.mock.calls.some(([path]) => path === "/leave/requests")).toBe(false);

    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "Family visit" } });
    fireEvent.click(send());

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [, init] = api.POST.mock.calls.find(([path]) => path === "/leave/requests")!;
    expect(init.body).toEqual({ leave_type_id: "type-cl", start_date: "2026-12-14", end_date: "2026-12-15", start_half: "first", end_half: "second", reason: "Family visit" });
    expect(init.params.header["Idempotency-Key"]).toMatch(/^[0-9a-f-]{36}$/);
    expect(toast.success).toHaveBeenCalledWith("Leave requested for Mon 14 Dec to Tue 15 Dec: 2 days. Your approver has been told.");
  });

  it("shows the API's refusal in words", async () => {
    api.POST.mockImplementation((path: string, init: { body: LeaveRange }) =>
      path === "/leave/requests/preview"
        ? answer(preview(init.body))
        : answer({ type: "urn:verve:problem:leave-overlap", title: "leave-overlap", status: 409 }, 409),
    );
    const { dialog, day, send, onClose } = renderDrawer();
    fireEvent.click(day("2026-12-14"));
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "Family visit" } });
    await waitFor(() => expect(send().disabled).toBe(false));
    fireEvent.click(send());

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toBe("You already have leave then. These dates overlap another request of yours that is waiting or approved.");
    expect(onClose).not.toHaveBeenCalled();
  });
});
