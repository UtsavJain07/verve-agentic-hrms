import { Suspense, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BankDetailsLink } from "@/components/payslips/bank-details-link";
import { PayslipPage } from "@/components/payslips/payslip-page";
import { Payslips } from "@/components/payslips/payslips";
import { ViewerProvider } from "@/components/session/viewer-provider";
import type { Viewer } from "@/lib/session/viewer";

import { API_PAYSLIP_ITEMS, actor, apiPayslip, viewerAs } from "../../support/payroll";

const search = vi.hoisted(() => ({ params: new URLSearchParams() }));
vi.mock("next/navigation", () => ({ useSearchParams: () => search.params }));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

/** Who the server reads from the session cookie. */
const session = vi.hoisted(() => ({ viewer: null as Viewer | null }));
vi.mock("@/lib/server/viewer", () => ({ getViewer: async () => session.viewer }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

function problem(slug: string, status: number) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status }, status);
}

const PRIYA = viewerAs("employee", actor("Priya Nair"));
const ROHAN = viewerAs("hr");
const ARJUN = viewerAs("manager", actor("Arjun Mehta"));
const KABIR = viewerAs("admin", actor("Kabir Shah"));

const REASON = "Payroll correction ticket 4127, approved by finance";

interface Query {
  employee?: string;
  break_glass_reason?: string;
  cursor?: string;
  limit?: number;
}

/** Renders `ui` for `viewer`, and lets the viewer promise settle. */
async function renderAs(viewer: Viewer, ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    render(
      <ViewerProvider viewer={Promise.resolve(viewer)}>
        <QueryClientProvider client={client}>
          <Suspense fallback={<p>Loading</p>}>{ui}</Suspense>
        </QueryClientProvider>
      </ViewerProvider>,
    );
  });
}

function listQueries(): Query[] {
  return api.GET.mock.calls.filter(([path]) => path === "/payslips").map(([, init]) => init.params.query);
}

function detailReads(): { path: { payslip_id: string }; query?: Query }[] {
  return api.GET.mock.calls.filter(([path]) => path === "/payslips/{payslip_id}").map(([, init]) => init.params);
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  search.params = new URLSearchParams();
});

describe("the payslips page", () => {
  beforeEach(() => {
    api.GET.mockImplementation((path: string) =>
      path === "/payslips" ? answer({ items: API_PAYSLIP_ITEMS, next_cursor: null }) : answer(apiPayslip()),
    );
  });

  it("lists your own payslips by year, with the newest as a donut of where gross pay went", async () => {
    await renderAs(PRIYA, <Payslips />);
    const latest = await screen.findByTestId("latest-payslip");
    expect(within(latest).getByRole("heading", { name: "October 2026" })).toBeTruthy();
    expect(within(latest).getByTestId("pay-donut")).toBeTruthy();
    expect(within(latest).getByRole("link", { name: "Open payslip" }).getAttribute("href")).toBe("/app/payslips/slip-2026-10");
    expect(screen.getAllByTestId("payslip-card").map((card) => card.getAttribute("data-period"))).toEqual(["2026-10", "2026-09", "2026-03"]);
    expect(screen.getByRole("heading", { name: "Financial year 2025-26" })).toBeTruthy();
    // Your own list asks for no one in particular; the donut reads the newest payslip in full.
    expect(listQueries()[0]).toEqual({ employee: undefined, fy: undefined, cursor: undefined, limit: 24 });
    await waitFor(() => expect(detailReads()).toEqual([{ path: { payslip_id: "slip-2026-10" } }]));
    expect(screen.queryByRole("heading", { name: /^Payslips of/ })).toBeNull();
  });

  it("shows HR someone else's payslips, saying whose they are", async () => {
    search.params = new URLSearchParams({ employee: "emp-priya" });
    await renderAs(ROHAN, <Payslips />);
    expect(await screen.findByRole("heading", { name: "Payslips of Priya Nair" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the profile" }).getAttribute("href")).toBe("/app/people/emp-priya?tab=job");
    expect(listQueries()[0]?.employee).toBe("emp-priya");
    expect(screen.queryByTestId("break-glass")).toBeNull();
  });

  it("tells a manager that a team member's payslips are private", async () => {
    search.params = new URLSearchParams({ employee: "emp-priya" });
    api.GET.mockImplementation(() => problem("forbidden", 403));
    await renderAs(ARJUN, <Payslips />);
    expect((await screen.findByTestId("payslips-private")).textContent).toBe("Payslips are private: only the person and HR can read them.");
  });

  it("says when there are no payslips yet", async () => {
    api.GET.mockImplementation(() => answer({ items: [], next_cursor: null }));
    await renderAs(PRIYA, <Payslips />);
    expect(await screen.findByTestId("payslips-empty")).toBeTruthy();
  });
});

describe("an admin reading someone's payslips", () => {
  beforeEach(() => {
    search.params = new URLSearchParams({ employee: "emp-priya" });
    api.GET.mockImplementation((path: string, init: { params: { query: Query } }) => {
      const older = init.params.query.cursor === "page-2";
      return answer({ items: older ? API_PAYSLIP_ITEMS.slice(2) : API_PAYSLIP_ITEMS.slice(0, 2), next_cursor: older ? null : "page-2" });
    });
  });

  it("asks for a reason first, and reads nothing until one is given", async () => {
    await renderAs(KABIR, <Payslips />);
    const prompt = await screen.findByTestId("break-glass");
    expect(prompt.textContent).toContain("Payslips are private to each person and HR.");
    fireEvent.change(within(prompt).getByLabelText("Why do you need them?"), { target: { value: "Checking" } });
    fireEvent.click(within(prompt).getByRole("button", { name: "Read payslips and record why" }));
    expect(await within(prompt).findByText("Give a reason of at least 10 characters. It is kept in the audit log.")).toBeTruthy();
    expect(api.GET).not.toHaveBeenCalled();
  });

  it("sends the reason with the request only, and again for older payslips", async () => {
    await renderAs(KABIR, <Payslips />);
    const prompt = await screen.findByTestId("break-glass");
    fireEvent.change(within(prompt).getByLabelText("Why do you need them?"), { target: { value: `  ${REASON}  ` } });
    fireEvent.click(within(prompt).getByRole("button", { name: "Read payslips and record why" }));

    const list = await screen.findByTestId("payslips");
    expect(within(list).getByRole("status").textContent).toContain("This read was recorded in the audit log with your reason.");
    expect(within(list).getByRole("heading", { name: "Payslips of Priya Nair" })).toBeTruthy();
    expect(within(list).getAllByTestId("payslip-card")).toHaveLength(2);
    expect(listQueries()).toEqual([{ employee: "emp-priya", break_glass_reason: REASON, cursor: undefined, limit: 24 }]);

    fireEvent.click(within(list).getByRole("button", { name: "Show older payslips" }));
    await waitFor(() => expect(within(list).getAllByTestId("payslip-card")).toHaveLength(3));
    expect(listQueries()[1]).toEqual({ employee: "emp-priya", break_glass_reason: REASON, cursor: "page-2", limit: 24 });
    expect(within(list).queryByRole("button", { name: "Show older payslips" })).toBeNull();
    // The reason never reaches the address.
    expect(window.location.href).not.toContain("break_glass");
  });

  it("explains a refused read and lets the reason be sent again", async () => {
    api.GET.mockImplementation(() => answer({ type: "urn:verve:problem:service-busy", title: "The service is busy", status: 503 }, 503));
    await renderAs(KABIR, <Payslips />);
    const prompt = await screen.findByTestId("break-glass");
    fireEvent.change(within(prompt).getByLabelText("Why do you need them?"), { target: { value: REASON } });
    fireEvent.click(within(prompt).getByRole("button", { name: "Read payslips and record why" }));
    expect((await within(prompt).findByRole("alert")).textContent).toBe("The service is busy. Try again in a moment.");
    expect(within(prompt).getByRole("button", { name: "Read payslips and record why" }).hasAttribute("disabled")).toBe(false);
  });
});

describe("one payslip", () => {
  it("shows your own payslip, whose way back is the page's", async () => {
    api.GET.mockImplementation(() => answer(apiPayslip()));
    await renderAs(PRIYA, <PayslipPage id="slip-2026-10" />);
    const sheet = await screen.findByTestId("payslip");
    expect(within(sheet).getByTestId("payslip-net").textContent).toContain("1,00,449");
    expect(within(sheet).getByTestId("payslip-footer").textContent).toContain("Simplified and illustrative; not tax advice.");
    expect(screen.queryByRole("link", { name: /^All of/ })).toBeNull();
    expect(screen.queryByTestId("payslip-draft")).toBeNull();
  });

  it("marks a payslip of a run not yet finalized as a draft, and leads HR back to that person's list", async () => {
    api.GET.mockImplementation(() => answer(apiPayslip(undefined, { run_status: "in_review", released_at: null })));
    await renderAs(ROHAN, <PayslipPage id="slip-2026-10" />);
    expect((await screen.findByTestId("payslip-draft")).textContent).toContain("A draft: its run is not finalized yet");
    expect(screen.getByRole("link", { name: "All of Priya's payslips" }).getAttribute("href")).toBe("/app/payslips?employee=emp-priya");
  });

  it("asks an admin for a reason when the plain read is refused, then shows the payslip", async () => {
    api.GET.mockImplementation((path: string, init: { params: { query?: Query } }) =>
      init.params.query?.break_glass_reason ? answer(apiPayslip()) : problem("forbidden", 403),
    );
    await renderAs(KABIR, <PayslipPage id="slip-2026-10" />);
    const prompt = await screen.findByTestId("break-glass");
    expect(prompt.textContent).toContain("This payslip is private to its person and HR.");
    fireEvent.change(within(prompt).getByLabelText("Why do you need them?"), { target: { value: REASON } });
    fireEvent.click(within(prompt).getByRole("button", { name: "Read the payslip and record why" }));

    expect(await screen.findByTestId("payslip")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("This read was recorded in the audit log with your reason.");
    expect(detailReads()).toEqual([{ path: { payslip_id: "slip-2026-10" } }, { path: { payslip_id: "slip-2026-10" }, query: { break_glass_reason: REASON } }]);
  });

  it("tells anyone else that the payslip is private", async () => {
    api.GET.mockImplementation(() => problem("forbidden", 403));
    await renderAs(ARJUN, <PayslipPage id="slip-2026-10" />);
    expect(await screen.findByTestId("payslip-private")).toBeTruthy();
    expect(screen.queryByTestId("break-glass")).toBeNull();
  });

  it("says when there is no such payslip", async () => {
    api.GET.mockImplementation(() => problem("not-found", 404));
    await renderAs(PRIYA, <PayslipPage id="slip-nope" />);
    const missing = await screen.findByTestId("payslip-missing");
    expect(within(missing).getByRole("heading", { name: "There is no such payslip" })).toBeTruthy();
    expect(within(missing).getByRole("link", { name: "All payslips" }).getAttribute("href")).toBe("/app/payslips");
  });
});

describe("the way to your bank details", () => {
  it("leads to the private details on your own profile", async () => {
    session.viewer = PRIYA;
    render((await BankDetailsLink())!);
    expect(screen.getByRole("link", { name: "your bank details" }).getAttribute("href")).toBe("/app/people/emp-priya?tab=private");
    expect(screen.getByText(/a change there goes to HR for approval/)).toBeTruthy();
  });

  it("is left out for someone with no employee record, or no session", async () => {
    session.viewer = { ...KABIR, employee: null };
    expect(await BankDetailsLink()).toBeNull();
    session.viewer = null;
    expect(await BankDetailsLink()).toBeNull();
  });
});
