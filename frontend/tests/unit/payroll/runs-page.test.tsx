import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Runs } from "@/components/payroll/runs";
import type { PayrollRun } from "@/lib/api/types";
import { publish } from "@/lib/notifications/stream-bus";

import { API_SUMMARY, ROHAN_REF, apiRun } from "../../support/payroll";

vi.mock("motion/react", () => import("../../support/motion"));

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

/** What openapi-fetch resolves to: data on success, a problem document on failure. */
function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

function problem(slug: string, status: number) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status }, status);
}

const META = { name: "Verve", clock: { today: "2026-12-10", timezone: "Asia/Kolkata", now: "2026-12-10T05:00:00Z", frozen: true } };

const SEPTEMBER = apiRun({
  id: "run-2026-09",
  period: "2026-09",
  status: "paid",
  allowed_actions: [],
  open_anomalies: { high: 0, medium: 0, low: 0 },
  finalized_by: ROHAN_REF,
  finalized_at: "2026-09-29T10:00:00Z",
  paid_by: ROHAN_REF,
  paid_at: "2026-09-30T10:00:00Z",
});

/** The API's side: the runs listed, and whether a rules file covers FY 2026-27. */
let runs: PayrollRun[] = [];
let rulesCovered = true;

function serve() {
  api.GET.mockImplementation((path: string) => {
    switch (path) {
      case "/meta":
        return answer(META);
      case "/payroll/runs":
        return answer({ items: runs, next_cursor: null });
      case "/payroll/runs/{run_id}/summary":
        return answer(API_SUMMARY);
      case "/payroll/rules/{fy}":
        return rulesCovered ? answer({ fy: "FY2026-27", version: "FY2026-27+3f9a1c2b7d4e", rules: {}, sources: [] }) : problem("not-found", 404);
      default:
        return problem("not-found", 404);
    }
  });
}

function renderRuns() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Runs />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  router.push.mockReset();
  runs = [apiRun(), SEPTEMBER];
  rulesCovered = true;
  serve();
});

describe("the runs page", () => {
  it("shows a card per run: the month, a compact stepper, the people, the net pay and who acted", async () => {
    renderRuns();
    const cards = await screen.findAllByTestId("run-card");
    expect(cards.map((card) => card.getAttribute("data-period"))).toEqual(["2026-10", "2026-09"]);

    const october = cards[0]!;
    expect(within(october).getByRole("link", { name: "October 2026" }).getAttribute("href")).toBe("/app/payroll/runs/run-2026-10");
    expect(within(october).getByTestId("run-status").textContent).toBe("Computed");
    expect(within(october).getByRole("list", { name: "Status of the October 2026 run" }).querySelector("[aria-current='step']")?.getAttribute("data-step")).toBe(
      "computed",
    );
    expect(within(october).getByText("240")).toBeTruthy();
    expect(within(october).getByText("Meera Iyer")).toBeTruthy();
    await waitFor(() => expect(within(october).getByTestId("run-card-net").textContent).toMatch(/^₹2\.28\sCr$/));

    const september = cards[1]!;
    expect(within(september).getByTestId("run-status").textContent).toBe("Paid");
    expect(within(september).getByText("Rohan Kulkarni")).toBeTruthy();
  });

  it("moves a computing run along as progress arrives, without a reload", async () => {
    runs = [apiRun({ status: "computing", progress_done: 100, progress_total: 240, allowed_actions: [] })];
    renderRuns();
    expect((await screen.findByTestId("run-card-progress")).textContent).toBe("Computing: 100 of 240 people");

    runs = [apiRun()];
    act(() => publish("payroll.progress", { run_id: "run-2026-10" }));
    await waitFor(() => expect(screen.getByTestId("run-card").getAttribute("data-status")).toBe("computed"));
    expect(screen.queryByTestId("run-card-progress")).toBeNull();
  });

  it("says so when there are no runs yet", async () => {
    runs = [];
    renderRuns();
    expect(await screen.findByTestId("runs-empty")).toBeTruthy();
    expect(screen.getByTestId("run-count").textContent).toBe("No runs yet.");
  });
});

describe("the new run dialog", () => {
  it("offers this month and the last, says why one is taken, and starts the other with an Idempotency-Key", async () => {
    runs = [apiRun({ id: "run-2026-11", period: "2026-11" })];
    api.POST.mockImplementation(() => answer(apiRun({ id: "run-2026-12", period: "2026-12", status: "draft" }), 201));
    renderRuns();
    fireEvent.click(await screen.findByRole("button", { name: "New run" }));

    const dialog = await screen.findByRole("dialog", { name: "New run" });
    const months = await within(dialog).findAllByTestId("run-month");
    expect(months.map((month) => month.getAttribute("data-period"))).toEqual(["2026-12", "2026-11"]);
    await waitFor(() => expect(within(months[0]!).getByRole("radio")).toHaveProperty("checked", true));
    const november = within(months[1]!).getByRole("radio");
    expect(november).toHaveProperty("disabled", true);
    expect(within(months[1]!).getByText("November 2026 already has a run.")).toBeTruthy();
    expect(within(months[1]!).getByRole("link", { name: "Open it: the November 2026 run" }).getAttribute("href")).toBe("/app/payroll/runs/run-2026-11");

    fireEvent.click(within(dialog).getByRole("button", { name: "Start the December 2026 run" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/app/payroll/runs/run-2026-12"));
    const [path, init] = api.POST.mock.calls[0]!;
    expect(path).toBe("/payroll/runs");
    expect(init.body).toEqual({ period: "2026-12" });
    expect(init.params.header["Idempotency-Key"]).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("says why neither month can start when no rules cover the year", async () => {
    rulesCovered = false;
    runs = [];
    renderRuns();
    fireEvent.click(await screen.findByRole("button", { name: "New run" }));
    const dialog = await screen.findByRole("dialog", { name: "New run" });
    await waitFor(() => expect(within(dialog).getAllByText("No payroll rules cover the financial year 2026-27 yet.")).toHaveLength(2));

    fireEvent.click(within(dialog).getByRole("button", { name: "Start the run" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("There is no month to start");
    expect(api.POST).not.toHaveBeenCalled();
  });

  it("explains a refusal from the API in plain words", async () => {
    runs = [];
    api.POST.mockImplementation(() => problem("payroll-run-exists", 409));
    renderRuns();
    fireEvent.click(await screen.findByRole("button", { name: "New run" }));
    const dialog = await screen.findByRole("dialog", { name: "New run" });
    fireEvent.click(await within(dialog).findByRole("button", { name: "Start the December 2026 run" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("There is already a run for that month");
    expect(router.push).not.toHaveBeenCalled();
  });
});
