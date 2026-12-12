import { Suspense } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Run } from "@/components/payroll/run";
import { ViewerProvider } from "@/components/session/viewer-provider";
import { queryKeys } from "@/lib/api/query-keys";
import type { PayrollAnomaly, PayrollRun, RunPayslipRow } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

import { API_ANOMALIES, API_SUMMARY, MEERA, MEERA_REF, ROHAN, apiRun, viewerAs } from "../../support/payroll";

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

const SLIP_ROW: RunPayslipRow = {
  id: "slip-dev",
  employee_id: "emp-dev",
  employee_name: "Dev Malhotra",
  employee_code: "VRV-0187",
  title: "Engineer",
  department_id: "dept-eng",
  department_name: "Engineering",
  location_name: "Bengaluru",
  paid_days: "22.0",
  lop_days: "0.0",
  gross: "90000.00",
  deductions: "9000.00",
  net: "81000.00",
  employer: "1800.00",
  open_anomalies: 1,
};

/** The API's side: the run, its anomalies, and what a step answers (null: it goes through). */
let current: PayrollRun;
let anomalies: PayrollAnomaly[];
let refuseStep: { slug: string; status: number } | null;

function serve() {
  api.GET.mockImplementation((path: string, init?: { params?: { query?: { status?: string } } }) => {
    switch (path) {
      case "/payroll/runs/{run_id}":
        return answer(current);
      case "/payroll/runs/{run_id}/summary":
        return answer(API_SUMMARY);
      case "/payroll/runs/{run_id}/anomalies": {
        const status = init?.params?.query?.status;
        return answer(anomalies.filter((item) => !status || item.status === status));
      }
      case "/payroll/runs/{run_id}/payslips":
        return answer({ items: [SLIP_ROW], next_cursor: null });
      case "/departments":
        return answer([{ id: "dept-eng", name: "Engineering", hue: 4 }]);
      default:
        return problem("not-found", 404);
    }
  });
  api.POST.mockImplementation((path: string, init: { body?: { note?: string; items?: { id: string }[] }; params?: { path?: { anomaly_id?: string } } }) => {
    if (path === "/payroll/anomalies/{anomaly_id}/accept") {
      const id = init.params?.path?.anomaly_id;
      anomalies = anomalies.map((item) => (item.id === id ? { ...item, status: "accepted", note: init.body?.note ?? null, version: item.version + 1 } : item));
      current = { ...current, open_anomalies: { ...current.open_anomalies, high: 0 }, version: current.version };
      return answer(anomalies.find((item) => item.id === id));
    }
    if (path === "/payroll/anomalies/accept") {
      const ids = init.body?.items?.map((item) => item.id) ?? [];
      anomalies = anomalies.map((item) => (ids.includes(item.id) ? { ...item, status: "accepted" } : item));
      return answer({ succeeded: ids.length, failed: 0, results: ids.map((id) => ({ id, status: 200, anomaly: null, problem_type: null, detail: null })) });
    }
    if (refuseStep) {
      return problem(refuseStep.slug, refuseStep.status);
    }
    const next: Record<string, Partial<PayrollRun>> = {
      "/payroll/runs/{run_id}/compute": { status: "computing", progress_done: 0, progress_total: 240, allowed_actions: [] },
      "/payroll/runs/{run_id}/submit-review": { status: "in_review", submitted_by: MEERA_REF, allowed_actions: ["reopen"] },
      "/payroll/runs/{run_id}/finalize": { status: "finalized", finalized_by: { id: ROHAN.id, name: ROHAN.name }, allowed_actions: ["mark_paid"] },
      "/payroll/runs/{run_id}/reopen": { status: "draft", submitted_by: null, allowed_actions: ["compute"] },
      "/payroll/runs/{run_id}/mark-paid": { status: "paid", allowed_actions: [] },
    };
    current = { ...current, ...next[path], version: current.version + 1 };
    return answer(current, path.endsWith("/compute") ? 202 : 200);
  });
}

/** Renders the run page for `viewer`, and lets the viewer promise settle. */
async function renderRun(viewer: Viewer = viewerAs("hr", MEERA)): Promise<QueryClient> {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    render(
      <ViewerProvider viewer={Promise.resolve(viewer)}>
        <QueryClientProvider client={client}>
          <Suspense fallback={<p>Loading</p>}>
            <Run id="run-2026-10" />
          </Suspense>
        </QueryClientProvider>
      </ViewerProvider>,
    );
  });
  return client;
}

function stepCalls(path: string) {
  return api.POST.mock.calls.filter(([called]) => called === path);
}

async function actionButton(name: string): Promise<HTMLElement> {
  return within(await screen.findByTestId("run-actions")).findByRole("button", { name });
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  current = apiRun();
  anomalies = API_ANOMALIES;
  refuseStep = null;
  serve();
});

describe("a payroll run", () => {
  it("shows its month, status, full stepper, who did what and the rules version", async () => {
    await renderRun();
    const header = await screen.findByTestId("run-header");
    expect(within(header).getByRole("heading", { name: "October 2026" })).toBeTruthy();
    expect(within(header).getByTestId("run-status").textContent).toBe("Computed");
    const stepper = within(header).getByRole("list", { name: "Status of the October 2026 run" });
    expect(stepper.getAttribute("data-variant")).toBe("full");
    expect(stepper.querySelector("[aria-current='step']")?.getAttribute("data-step")).toBe("computed");
    const computed = [...header.querySelectorAll("dt")].find((term) => term.textContent === "Computed");
    expect(computed?.nextElementSibling?.textContent).toContain("Meera Iyer");
    expect(within(header).getByTestId("run-rules-version").textContent).toBe("FY2026-27+3f9a1c2b7d4e");
    expect(within(header).getByText(/Financial year 2026-27, 240 people/)).toBeTruthy();
  });

  it("shows what a computed run pays, its anomalies and its payslips", async () => {
    await renderRun();
    const results = await screen.findByTestId("run-results");
    expect(within(results).getByTestId("pay-sankey")).toBeTruthy();
    expect(within(results).getByTestId("department-bars")).toBeTruthy();
    expect(within(results).getByTestId("run-tickers").textContent).toContain("₹");
    expect(await screen.findByTestId("anomalies-panel")).toBeTruthy();
    const slip = await screen.findByTestId("run-payslip");
    expect(within(slip).getByRole("link", { name: "Dev Malhotra" }).getAttribute("href")).toBe("/app/payslips/slip-dev");
  });

  it("holds back submitting while a high anomaly is open, and says why", async () => {
    await renderRun();
    const submit = await actionButton("Submit for review");
    expect(submit.getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByTestId("submit-blocked").textContent).toBe(
      "1 high anomaly is still open: accept it with a note, or fix it and recompute, before submitting.",
    );
    fireEvent.click(submit);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(stepCalls("/payroll/runs/{run_id}/submit-review")).toHaveLength(0);
  });

  it("accepts the missing bank details with a note and its version, then the rest with one note", async () => {
    await renderRun();
    const panel = await screen.findByTestId("anomalies-panel");
    const bank = within(panel)
      .getAllByTestId("anomaly")
      .find((row) => row.getAttribute("data-rule") === "missing_bank")!;
    fireEvent.click(within(bank).getByRole("button", { name: "Accept missing bank details for Dev Malhotra" }));
    fireEvent.change(within(bank).getByLabelText("Why this is fine for Dev"), { target: { value: "New joiner; HR has the bank form on paper." } });
    fireEvent.click(within(bank).getByRole("button", { name: "Accept with this note" }));

    await waitFor(() => expect(stepCalls("/payroll/anomalies/{anomaly_id}/accept")).toHaveLength(1));
    const [, accepted] = stepCalls("/payroll/anomalies/{anomaly_id}/accept")[0]!;
    expect(accepted.params).toEqual({ path: { anomaly_id: "a-bank" }, header: { "If-Match": '"1"' } });
    expect(accepted.body).toEqual({ note: "New joiner; HR has the bank form on paper." });
    // The run's open high anomaly is gone, so submitting is allowed again.
    await waitFor(async () => expect((await actionButton("Submit for review")).getAttribute("aria-disabled")).toBeNull());

    fireEvent.click(within(panel).getByRole("button", { name: "Accept the rest" }));
    fireEvent.change(within(panel).getByLabelText(/One note for all 2 open/), { target: { value: "Checked each one with the team leads." } });
    fireEvent.click(within(panel).getByRole("button", { name: "Accept 2 with this note" }));
    await waitFor(() => expect(stepCalls("/payroll/anomalies/accept")).toHaveLength(1));
    const [, bulk] = stepCalls("/payroll/anomalies/accept")[0]!;
    expect(bulk.body).toEqual({
      items: [
        { id: "a-lop", version: 1 },
        { id: "a-net", version: 1 },
      ],
      note: "Checked each one with the team leads.",
    });
    await waitFor(() => expect(within(panel).getByTestId("anomaly-summary").textContent).toContain("Nothing open."));
  });

  it("submits for review with an optional note, naming the version it read", async () => {
    current = apiRun({ open_anomalies: { high: 0, medium: 1, low: 0 } });
    await renderRun();
    fireEvent.click(await actionButton("Submit for review"));
    const dialog = await screen.findByRole("dialog", { name: "Submit October 2026 for review" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Submit for review" }));
    await waitFor(() => expect(stepCalls("/payroll/runs/{run_id}/submit-review")).toHaveLength(1));
    const [, init] = stepCalls("/payroll/runs/{run_id}/submit-review")[0]!;
    expect(init).toEqual({ params: { path: { run_id: "run-2026-10" }, header: { "If-Match": '"4"' } }, body: { note: null } });
    await waitFor(() => expect(screen.getByTestId("run-header").getAttribute("data-status")).toBe("in_review"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("computes a draft at once and follows its progress to Computed, without a reload", async () => {
    current = apiRun({ status: "draft", computed_at: null, computed_by: null, people: 0, rules_version: null, allowed_actions: ["compute"] });
    const client = await renderRun();
    expect(await screen.findByTestId("run-no-results")).toBeTruthy();
    fireEvent.click(await actionButton("Compute"));
    await waitFor(() => expect(stepCalls("/payroll/runs/{run_id}/compute")).toHaveLength(1));
    expect(stepCalls("/payroll/runs/{run_id}/compute")[0]![1].params.header).toEqual({ "If-Match": '"4"' });
    await waitFor(() => expect(screen.getByTestId("run-header").getAttribute("data-status")).toBe("computing"));

    // The live connection refetches the run on each progress report.
    current = { ...current, progress_done: 120 };
    await act(() => client.invalidateQueries({ queryKey: queryKeys.payroll.run("run-2026-10") }));
    expect((await screen.findByTestId("stepper-progress")).textContent).toContain("120 of 240 people");

    current = apiRun({ version: 6 });
    await act(() => client.invalidateQueries({ queryKey: queryKeys.payroll.run("run-2026-10") }));
    await waitFor(() => expect(screen.getByTestId("run-header").getAttribute("data-status")).toBe("computed"));
    expect(await screen.findByTestId("run-results")).toBeTruthy();
  });

  it("asks before a recompute", async () => {
    current = apiRun({ open_anomalies: { high: 0, medium: 0, low: 0 } });
    await renderRun();
    fireEvent.click(await actionButton("Recompute"));
    const confirm = await screen.findByRole("alertdialog", { name: "Recompute October 2026?" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Recompute" }));
    await waitFor(() => expect(stepCalls("/payroll/runs/{run_id}/compute")).toHaveLength(1));
  });

  it("explains the four-eyes rule to whoever prepared the run, instead of finalizing", async () => {
    current = apiRun({ status: "in_review", submitted_by: MEERA_REF, allowed_actions: ["reopen"] });
    await renderRun(viewerAs("hr", MEERA));
    fireEvent.click(await actionButton("Finalize"));
    const dialog = await screen.findByTestId("finalize-dialog");
    expect(within(dialog).getByTestId("four-eyes").textContent).toBe("You computed and submitted this run; another HR user must finalize it.");
    expect(within(dialog).queryByRole("button", { name: /^Finalize/ })).toBeNull();
    fireEvent.click(within(dialog).getAllByRole("button", { name: "Close" }).at(-1)!);
    await waitFor(() => expect(screen.queryByTestId("finalize-dialog")).toBeNull());
    expect(stepCalls("/payroll/runs/{run_id}/finalize")).toHaveLength(0);
  });

  it("finalizes once the month is typed, with the run's version, and the stamp lands", async () => {
    current = apiRun({ status: "in_review", submitted_by: MEERA_REF, allowed_actions: ["finalize", "reopen"], open_anomalies: { high: 0, medium: 1, low: 1 } });
    anomalies = API_ANOMALIES.map((item) => (item.id === "a-bank" ? { ...item, status: "accepted", note: "Bank form is on paper." } : item));
    await renderRun(viewerAs("hr", ROHAN));
    fireEvent.click(await actionButton("Finalize"));
    const dialog = await screen.findByTestId("finalize-dialog");
    expect(within(dialog).getByTestId("four-eyes").textContent).toBe(
      "Meera Iyer computed and submitted this run; another HR user must finalize it. You did neither, so you can.",
    );
    await waitFor(() => expect(within(dialog).getByTestId("run-totals")).toBeTruthy());
    expect(within(dialog).getByTestId("finalize-anomalies").textContent).toContain("These 2 anomalies go out with the run as they are");

    fireEvent.change(within(dialog).getByLabelText("Type October 2026 to confirm"), { target: { value: "October 2026" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Finalize October 2026" }));
    await waitFor(() => expect(stepCalls("/payroll/runs/{run_id}/finalize")).toHaveLength(1));
    expect(stepCalls("/payroll/runs/{run_id}/finalize")[0]![1].params.header).toEqual({ "If-Match": '"4"' });
    expect((await within(dialog).findByTestId("stamp")).getAttribute("data-decision")).toBe("finalize");
    await waitFor(() => expect(screen.queryByTestId("finalize-dialog")).toBeNull(), { timeout: 3000 });
    expect(screen.getByTestId("run-header").getAttribute("data-status")).toBe("finalized");
  });

  it("reopens only with a note", async () => {
    current = apiRun({ status: "in_review", submitted_by: MEERA_REF, allowed_actions: ["reopen"] });
    await renderRun();
    fireEvent.click(await actionButton("Reopen"));
    const dialog = await screen.findByRole("dialog", { name: "Reopen October 2026" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Reopen the run" }));
    expect(await within(dialog).findByText("Say why the run is reopened. It goes on record with the withdrawn approval.")).toBeTruthy();
    expect(stepCalls("/payroll/runs/{run_id}/reopen")).toHaveLength(0);

    fireEvent.change(within(dialog).getByLabelText("Why it is reopened"), { target: { value: "Two joiners were missed." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Reopen the run" }));
    await waitFor(() => expect(stepCalls("/payroll/runs/{run_id}/reopen")).toHaveLength(1));
    expect(stepCalls("/payroll/runs/{run_id}/reopen")[0]![1].body).toEqual({ note: "Two joiners were missed." });
  });

  it("explains a step the API refused, and reads the run again when it was out of date", async () => {
    current = apiRun({ open_anomalies: { high: 0, medium: 0, low: 0 } });
    refuseStep = { slug: "precondition-failed", status: 412 };
    await renderRun();
    fireEvent.click(await actionButton("Recompute"));
    const confirm = await screen.findByRole("alertdialog");
    const reads = api.GET.mock.calls.filter(([path]) => path === "/payroll/runs/{run_id}").length;
    fireEvent.click(within(confirm).getByRole("button", { name: "Recompute" }));
    expect((await within(confirm).findByRole("alert")).textContent).toBe(
      "This changed while you were looking. Someone else changed it first. It has been reloaded: check it and try again.",
    );
    await waitFor(() => expect(api.GET.mock.calls.filter(([path]) => path === "/payroll/runs/{run_id}").length).toBeGreaterThan(reads));
  });

  it("says when the run does not exist", async () => {
    api.GET.mockImplementation(() => problem("not-found", 404));
    await renderRun();
    expect(await screen.findByTestId("run-missing")).toBeTruthy();
  });
});
