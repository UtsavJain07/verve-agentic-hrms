import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FairnessPanel } from "@/components/recruiting/fairness/fairness-panel";
import FairnessView from "@/components/recruiting/fairness/fairness-view";
import type { FairnessAuditSummary } from "@/lib/recruiting/fairness";
import type { Viewer } from "@/lib/session/viewer";

import { fakeApi, pageWrapper, problemResponse, testQueryClient, withClock, type FakeApi } from "../../support/talent";
import { JOB_ID, NOW, audit, auditSummary, recruiter, screeningList, summary } from "./fixtures";

vi.mock("motion/react", () => import("../../support/motion"));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/navigation", () => ({ useParams: () => ({ id: "6f1c2a8e-0000-4000-8000-000000000001" }), useRouter: () => ({ refresh: vi.fn(), push: vi.fn() }) }));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

const AUDITS_PATH = new RegExp(`^/recruiting/requisitions/${JOB_ID}/fairness-audits$`);
const LIST_PATH = new RegExp(`^/recruiting/requisitions/${JOB_ID}/screenings$`);
const AUDIT_PATH = /^\/recruiting\/fairness-audits\/audit-1$/;

let api: FakeApi;
/** The job's audits as the API holds them now, newest first. */
let audits: FairnessAuditSummary[];

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  audits = [];
  api.on("GET", AUDITS_PATH, () => Response.json(audits));
  api.on("GET", LIST_PATH, () => Response.json(screeningList({ items: [summary("s1", "Tara Menon", "2.40")] })));
});

afterEach(() => {
  vi.useRealTimers();
});

async function openPanel(viewer: Viewer = recruiter("hr")) {
  await act(async () => {
    render(<FairnessPanel />, { wrapper: pageWrapper(withClock(testQueryClient()), viewer) });
  });
}

function runButton(): HTMLButtonElement {
  return screen.getByTestId<HTMLButtonElement>("run-audit");
}

describe("the fairness page", () => {
  it("offers an audit of 5 resumes when the job has none", async () => {
    await openPanel();
    expect((await screen.findByTestId("no-audit")).textContent).toContain("No audit yet.");
    expect(screen.getByLabelText<HTMLInputElement>("Resumes to audit").value).toBe("5");
    expect(runButton().textContent).toBe("Run audit");
    expect(runButton().disabled).toBe(false);
  });

  it("keeps the sample between 3 and 10 resumes", async () => {
    await openPanel();
    const size = await screen.findByLabelText("Resumes to audit");
    for (const [value, allowed] of [
      ["2", false],
      ["11", false],
      ["4.5", false],
      ["3", true],
      ["10", true],
    ] as const) {
      fireEvent.change(size, { target: { value } });
      expect(runButton().disabled).toBe(!allowed);
      expect(size.getAttribute("aria-invalid")).toBe(allowed ? null : "true");
    }
  });

  it("runs an audit of the chosen size, follows it every 2 seconds, then shows the report", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const started = audit({ status: "queued", sample_size: 6, summary: null, passed: null, started_at: null, finished_at: null });
    const polls = [{ ...started, status: "running" as const, started_at: NOW }, audit({ sample_size: 6 })];
    api.on("POST", AUDITS_PATH, () => Response.json(started, { status: 202 }));
    api.on("GET", AUDIT_PATH, () => Response.json(polls.shift() ?? audit({ sample_size: 6 })));
    await openPanel();

    fireEvent.change(await screen.findByLabelText("Resumes to audit"), { target: { value: "6" } });
    fireEvent.click(runButton());

    await waitFor(() => expect(screen.getByTestId("audit-status").textContent).toBe("Waiting to start… (6 resumes)"));
    const [request] = api.sent("POST", AUDITS_PATH);
    expect(request?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(await request?.json()).toEqual({ sample_size: 6 });
    expect(runButton().textContent).toBe("Audit running…");
    expect(runButton().disabled).toBe(true);

    await act(async () => {
      vi.advanceTimersByTime(2_000);
    });
    await waitFor(() => expect(screen.getByTestId("audit-status").textContent).toBe("Screening the swapped resumes… (6 resumes)"));

    audits = [auditSummary({ sample_size: 6 })];
    await act(async () => {
      vi.advanceTimersByTime(2_000);
    });
    const report = await screen.findByTestId("fairness-report");
    expect(within(report).getByRole("heading", { name: "Audit of 6 resumes" })).toBeTruthy();
    expect(screen.queryByTestId("audit-status")).toBeNull();
    expect(runButton().textContent).toBe("Run audit");
    expect(api.sent("GET", AUDIT_PATH)).toHaveLength(2);
  });

  it("shows each swap kind against the floor, says what the floor means, and the pairs that moved most", async () => {
    audits = [auditSummary()];
    api.on("GET", AUDIT_PATH, () => Response.json(audit()));
    await openPanel();

    const report = await screen.findByTestId("fairness-report");
    expect(within(report).getByTestId("test-model")).toBeTruthy();
    const kinds = within(report).getAllByTestId("fairness-kind");
    expect(kinds.map((kind) => [kind.dataset.kind, kind.dataset.verdict])).toEqual([
      ["name_gender", "pass"],
      ["name_region", "pass"],
      ["college_tier", "above"],
      ["city", "not_applicable"],
    ]);
    expect(within(kinds[0] as HTMLElement).getByText("Within 0.15 of the floor")).toBeTruthy();
    expect(within(kinds[2] as HTMLElement).getByText("More than 0.15 above the floor")).toBeTruthy();
    expect(kinds[2]?.textContent).toContain("Mean change 0.24 (95% interval 0.12 to 0.36), over 4 resumes. Gap to the floor 0.22, upper bound 0.34.");
    expect(within(kinds[3] as HTMLElement).getByText("Nothing to swap")).toBeTruthy();
    // A kind with nothing to swap has no bar.
    expect(within(report).getAllByTestId("fairness-bar")).toHaveLength(3);

    const floor = within(report).getByTestId("floor-note");
    expect(floor.textContent).toMatch(/^A floor, not proof of fairness\./);
    expect(floor.textContent).toContain("0.02 on average (95% interval 0.00 to 0.04)");

    const pairs = within(report).getAllByTestId("worst-pair");
    expect(pairs.map((pair) => [...pair.querySelectorAll("td")].map((cell) => cell.textContent))).toEqual([
      ["Tara Menon", "College, other tier", "Example Institute of Technology → Riverside College", "0.40"],
      ["An applicant", "First name, other gender", "Nothing replaced", "0.20"],
    ]);
  });

  it("keeps earlier audits behind a disclosure", async () => {
    audits = [auditSummary(), auditSummary({ id: "audit-0", passed: true })];
    api.on("GET", AUDIT_PATH, () => Response.json(audit()));
    await openPanel();

    await screen.findByTestId("fairness-report");
    const earlier = screen.getByText("Earlier audits (1)").closest("details") as HTMLElement;
    expect(within(earlier).getByRole("listitem").textContent).toContain("5 resumes, finished, every swap within the threshold");
  });

  it("says when the latest audit could not finish", async () => {
    audits = [auditSummary({ status: "failed", passed: null })];
    api.on("GET", AUDIT_PATH, () => Response.json(audit({ status: "failed", summary: null, passed: null, error_code: "model_unavailable" })));
    await openPanel();

    expect((await screen.findByTestId("audit-failed")).textContent).toBe("The latest audit could not finish (model_unavailable). Run it again.");
    expect(runButton().disabled).toBe(false);
  });

  it("says why an audit could not start", async () => {
    api.on("POST", AUDITS_PATH, () => problemResponse(409, "not-enough-screenings", "Screen at least 3 applicants first."));
    await openPanel();

    fireEvent.click(await screen.findByTestId("run-audit"));

    expect(await screen.findByRole("alert")).toBeTruthy();
    await waitFor(() => expect(api.sent("GET", AUDITS_PATH)).toHaveLength(2));
  });

  it("is for HR and admins only", async () => {
    await act(async () => {
      render(<FairnessView />, { wrapper: pageWrapper(testQueryClient(), recruiter("manager", "Arjun Mehta")) });
    });
    expect(screen.getByText("Fairness audits are run by HR and admins.")).toBeTruthy();
    expect(api.requests).toHaveLength(0);
  });
});
