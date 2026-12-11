import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ClockCard } from "@/components/attendance/clock-card";
import type { AttendanceDay } from "@/lib/api/types";
import type { ApiClock } from "@/lib/time/queries";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** The office runs on UTC here, and the API's clock agrees with the browser's. */
const CLOCK: ApiClock = { today: "2026-12-10", timeZone: "UTC", offsetMs: 0 };

function day(overrides: Partial<AttendanceDay>): AttendanceDay {
  return {
    date: "2026-12-10",
    status: "present",
    check_in: null,
    check_out: null,
    minutes: null,
    mode: null,
    holiday: null,
    note: null,
    source: null,
    version: 1,
    ...overrides,
  };
}

function renderCard(today: AttendanceDay | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ClockCard day={today} loading={false} error={null} clock={CLOCK} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.POST.mockReset();
  api.POST.mockImplementation(() => answer({}));
});

describe("ClockCard", () => {
  it("clocks in from home when that is chosen", async () => {
    renderCard(null);
    expect(screen.getByText("Not clocked in")).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: "Home" }));
    fireEvent.click(screen.getByRole("button", { name: "Clock in" }));

    await waitFor(() => expect(api.POST).toHaveBeenCalledWith("/attendance/clock", { body: { action: "in", mode: "wfh" } }));
  });

  it("clocks in at the office unless told otherwise", async () => {
    renderCard(null);
    expect((screen.getByRole("radio", { name: "Office" }) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Clock in" }));
    await waitFor(() => expect(api.POST).toHaveBeenCalledWith("/attendance/clock", { body: { action: "in", mode: "office" } }));
  });

  it("offers only clocking out once clocked in, and shows when the day began", async () => {
    renderCard(day({ check_in: "2026-12-10T03:45:00Z", mode: "office" }));
    expect(screen.getByText("Clocked in")).toBeTruthy();
    expect(screen.getByText("03:45")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Clock in" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Clock out" }));
    await waitFor(() => expect(api.POST).toHaveBeenCalledTimes(1));
    expect(api.POST.mock.calls[0]?.[1]).toMatchObject({ body: { action: "out" } });
  });

  it("sums up a finished day instead of offering a button", () => {
    renderCard(day({ check_in: "2026-12-10T03:30:00Z", check_out: "2026-12-10T11:35:00Z", minutes: 485, mode: "wfh" }));
    expect(screen.getByText("Done for today")).toBeTruthy();
    expect(screen.getByText("You worked 8 h 5 min from home today.")).toBeTruthy();
    expect(screen.getByText("Worked 8 h 5 min")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("wishes a good day off to someone on leave", () => {
    renderCard(day({ status: "on_leave" }));
    expect(screen.getByText("On leave")).toBeTruthy();
    expect(screen.getByText("You are on leave today. Enjoy the day off.")).toBeTruthy();
  });

  it("explains a refused punch in plain words", async () => {
    api.POST.mockImplementation(() => answer({ type: "urn:verve:problem:already-clocked-in", title: "Already clocked in", status: 409 }, 409));
    renderCard(null);
    fireEvent.click(screen.getByRole("button", { name: "Clock in" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("You are already clocked in");
    expect(alert.textContent).toContain("You clocked in earlier today.");
  });
});
