import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Leave } from "@/components/leave/leave";
import type { Balance } from "@/lib/api/types";

import { fakeApi, problemResponse, testQueryClient, withClock, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

/** An answer the test sends when it chooses, to hold one read back while the others arrive. */
function heldAnswer() {
  let send: (response: Response) => void = () => undefined;
  const answer = new Promise<Response>((resolve) => {
    send = resolve;
  });
  return { answer, send };
}

function balance(code: string, name: string, quota: string, overrides: Partial<Balance> = {}): Balance {
  return {
    leave_type_id: `type-${code.toLowerCase()}`,
    code,
    name,
    paid: true,
    annual_quota: quota,
    accrued_this_year: quota,
    balance: quota,
    pending: "0.0",
    available: quota,
    used_this_year: "0.0",
    ...overrides,
  };
}

const BALANCES = {
  employee_id: "emp-priya",
  year: 2026,
  items: [balance("CL", "Casual leave", "12.0"), balance("EL", "Earned leave", "18.0"), balance("LWP", "Leave without pay", "0.0", { paid: false })],
};

const WAITING_REQUEST = {
  id: "0193a7c2-0000-7000-8000-00000000f001",
  code: "LV-0053",
  employee: { id: "emp-priya", name: "Priya Nair" },
  leave_type: { id: "type-cl", code: "CL", name: "Casual leave" },
  start_date: "2026-12-21",
  end_date: "2026-12-21",
  start_half: "first",
  end_half: "second",
  days: "1.0",
  reason: "Family visit",
  status: "pending",
  decided_at: null,
  approval_id: null,
  created_at: "2026-12-01T04:30:00Z",
  version: 1,
};

const BALANCES_PATH = /^\/leave\/balances$/;
const REQUESTS_PATH = /^\/leave\/requests\?/;

let fake: FakeApi;

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
  fake.on("GET", /^\/holidays\?/, () => Response.json([]));
  fake.on("GET", REQUESTS_PATH, () => Response.json({ items: [WAITING_REQUEST], next_cursor: null }));
});

async function renderLeave() {
  await act(async () => {
    render(
      <QueryClientProvider client={withClock(testQueryClient(), "2026-12-10")}>
        <Leave />
      </QueryClientProvider>,
    );
  });
}

/*
 * Layout shift: "Your requests" sits below the balances, whose height is known
 * only once they arrive (and the other kinds of leave may need a row of their
 * own). So the page is drawn once the balances are in, never before.
 */
describe("the leave page's layout while it loads", () => {
  it("keeps its skeleton until the balances arrive, even when the requests come first", async () => {
    const balances = heldAnswer();
    fake.on("GET", BALANCES_PATH, () => balances.answer);
    await renderLeave();

    // The requests are read alongside the balances, not after them.
    await waitFor(() => expect(fake.sent("GET", REQUESTS_PATH)).toHaveLength(1));
    expect(screen.getByText("Loading your leave")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Your requests" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Apply for leave" })).toBeNull();

    await act(async () => {
      balances.send(Response.json(BALANCES));
    });

    const balancesSection = await screen.findByRole("region", { name: "Your balances" });
    const requests = screen.getByRole("region", { name: "Your requests" });
    expect(balancesSection.compareDocumentPosition(requests) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId("balance-CL").dataset.balance).toBe("12.0");
    expect(screen.getByTestId("balance-LWP")).toBeTruthy();
    // The requests read earlier are already in place: one read, no second one.
    expect(await screen.findAllByTestId("leave-request")).toHaveLength(1);
    expect(fake.sent("GET", REQUESTS_PATH)).toHaveLength(1);
    expect(screen.queryByText("Loading your leave")).toBeNull();
  });

  it("draws the requests section once, and keeps it while its rows arrive", async () => {
    const list = heldAnswer();
    fake.on("GET", BALANCES_PATH, () => Response.json(BALANCES));
    fake.on("GET", REQUESTS_PATH, () => list.answer);
    await renderLeave();

    const balancesSection = await screen.findByRole("region", { name: "Your balances" });
    const requests = screen.getByRole("region", { name: "Your requests" });
    expect(screen.queryAllByTestId("leave-request")).toHaveLength(0);

    await act(async () => {
      list.send(Response.json({ items: [WAITING_REQUEST], next_cursor: null }));
    });

    expect(await screen.findAllByTestId("leave-request")).toHaveLength(1);
    // The same nodes, not new ones drawn in their place: nothing above the rows moved.
    expect(screen.getByRole("region", { name: "Your balances" })).toBe(balancesSection);
    expect(screen.getByRole("region", { name: "Your requests" })).toBe(requests);
  });

  it("still shows the requests when the balances cannot be read", async () => {
    fake.on("GET", BALANCES_PATH, () => problemResponse(500, "internal"));
    await renderLeave();

    expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Your requests" })).toBeTruthy();
    expect(await screen.findAllByTestId("leave-request")).toHaveLength(1);
  });
});
