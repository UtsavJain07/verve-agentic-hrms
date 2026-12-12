import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import BankChangeControl from "@/components/profile/bank-change-control";
import { queryKeys } from "@/lib/api/query-keys";
import type { BankChangeRequest } from "@/lib/api/types";
import { getQueryClient } from "@/lib/query-client";

import { ROHAN_REF, apiBankChange } from "../../support/payroll";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

const BUSY = { type: "urn:verve:problem:service-busy", title: "The service is busy", status: 503 };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const WAITING = apiBankChange();
const APPROVED = apiBankChange({ status: "approved", version: 2, decided_at: "2026-12-10T06:00:00Z", decided_by: ROHAN_REF });

/** Your changes as the API lists them now. */
let listed: BankChangeRequest[] = [];

function requests(path: string) {
  return api.POST.mock.calls.filter(([called]) => called === path).map(([, init]) => init);
}

async function openDrawer() {
  fireEvent.click(screen.getByRole("button", { name: "Change bank account" }));
  await screen.findByLabelText("New account number");
}

function typeAccount(number: string) {
  fireEvent.change(screen.getByLabelText("New account number"), { target: { value: number } });
  fireEvent.change(screen.getByLabelText("The same number again"), { target: { value: number } });
}

/** What the live connection does when HR decides: your changes are read again. */
async function liveRefresh() {
  await act(() => getQueryClient().invalidateQueries({ queryKey: queryKeys.bankChanges }));
}

beforeEach(() => {
  getQueryClient().clear();
  api.GET.mockReset();
  api.POST.mockReset();
  router.refresh.mockReset();
  listed = [];
  api.GET.mockImplementation(() => answer(listed));
});

describe("the bank change control", () => {
  it("shows the change the page read as waiting, without reading it again", async () => {
    listed = [WAITING];
    render(<BankChangeControl currentMasked="XXXXXXXX1111" changes={[WAITING]} />);
    expect((await screen.findByTestId("bank-change-pending")).textContent).toContain("Change to XXXXXXXX4321 waiting for HR");
    expect(api.GET).not.toHaveBeenCalled();
  });

  it("sends a request with one key per request typed, then shows it waiting", async () => {
    api.POST.mockReturnValueOnce(answer(BUSY, 503)).mockReturnValueOnce(answer(BUSY, 503));
    render(<BankChangeControl currentMasked="XXXXXXXX1111" changes={[]} />);
    await openDrawer();

    typeAccount("123456781111");
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The service is busy");
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    await waitFor(() => expect(requests("/me/bank-account-changes")).toHaveLength(2));

    // The same request again keeps its key, so the API can tell it is a retry; another number is a new request.
    listed = [WAITING];
    api.POST.mockImplementation(() => answer(WAITING, 201));
    typeAccount("123456784321");
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    expect((await screen.findByTestId("bank-change-pending")).textContent).toContain("Change to XXXXXXXX4321 waiting for HR");

    const [first, retry, other] = requests("/me/bank-account-changes");
    expect(first.params.header["Idempotency-Key"]).toMatch(UUID);
    expect(retry.params.header["Idempotency-Key"]).toBe(first.params.header["Idempotency-Key"]);
    expect(other.params.header["Idempotency-Key"]).not.toBe(first.params.header["Idempotency-Key"]);
    expect(other.body).toEqual({ account_number: "123456784321", reason: null });
    // Your changes are read again, so the list everyone shares knows of the new one.
    await waitFor(() => expect(api.GET).toHaveBeenCalledWith("/me/bank-account-changes", expect.anything()));
    expect(router.refresh).not.toHaveBeenCalled();
  });

  it("withdraws a waiting change with no version to match, and offers a new change again", async () => {
    listed = [WAITING];
    api.POST.mockImplementation(() => {
      listed = [{ ...WAITING, status: "cancelled", version: 2 }];
      return answer(listed[0]);
    });
    render(<BankChangeControl currentMasked="XXXXXXXX1111" changes={[WAITING]} />);
    fireEvent.click(within(await screen.findByTestId("bank-change-pending")).getByRole("button", { name: "Withdraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw the change" }));

    expect(await screen.findByRole("button", { name: "Change bank account" })).toBeTruthy();
    expect(requests("/me/bank-account-changes/{change_id}/cancel")).toEqual([{ params: { path: { change_id: "change-1" } } }]);
    await waitFor(() => expect(api.GET).toHaveBeenCalled());
    expect(screen.queryByTestId("bank-change-pending")).toBeNull();
  });

  it("reads the page again once HR approves the change, and only once", async () => {
    const { rerender } = render(<BankChangeControl currentMasked="XXXXXXXX1111" changes={[WAITING]} />);
    await screen.findByTestId("bank-change-pending");

    listed = [APPROVED];
    await liveRefresh();
    await waitFor(() => expect(router.refresh).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole("button", { name: "Change bank account" })).toBeTruthy();

    // The page's new reading shows the same approval: nothing more to read.
    rerender(<BankChangeControl currentMasked="XXXXXXXX4321" changes={[APPROVED]} />);
    await liveRefresh();
    expect(router.refresh).toHaveBeenCalledTimes(1);
  });

  it("does not read the page again for changes approved before it was read", async () => {
    listed = [APPROVED];
    render(<BankChangeControl currentMasked="XXXXXXXX4321" changes={null} />);
    await waitFor(() => expect(api.GET).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole("button", { name: "Change bank account" })).toBeTruthy();
    await liveRefresh();
    expect(router.refresh).not.toHaveBeenCalled();
  });
});
