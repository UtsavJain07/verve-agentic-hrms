import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ScreeningPanel } from "@/components/recruiting/screening/screening-panel";
import ScreeningView from "@/components/recruiting/screening/screening-view";
import { BLIND_LABEL } from "@/lib/recruiting/blind";
import type { ScreeningList } from "@/lib/recruiting/screening";
import type { Viewer } from "@/lib/session/viewer";

import { fakeApi, pageWrapper, problemResponse, testQueryClient, withClock, type FakeApi } from "../../support/talent";
import { JOB_ID, NOW, approvedRubric, batch, recruiter, rubricView, screeningList, summary } from "./fixtures";

vi.mock("motion/react", () => import("../../support/motion"));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/navigation", () => ({ useParams: () => ({ id: "6f1c2a8e-0000-4000-8000-000000000001" }), useRouter: () => ({ refresh: vi.fn(), push: vi.fn() }) }));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

const LIST_PATH = new RegExp(`^/recruiting/requisitions/${JOB_ID}/screenings$`);
const RUBRIC_PATH = new RegExp(`^/recruiting/requisitions/${JOB_ID}/rubric$`);
const SETTINGS_PATH = new RegExp(`^/recruiting/requisitions/${JOB_ID}/screening-settings$`);
const BATCH_PATH = /^\/recruiting\/screening-batches\/batch-1$/;

/** The ranking the API sends once a batch is done: best first. */
const RANKED = [summary("s2", "Ira Shah", "2.60"), summary("s1", "Tara Menon", "2.40", { flags: ["injection_suspected"] })];

let api: FakeApi;
/** The job's screenings as the API holds them now; a test changes it as the API would. */
let list: ScreeningList;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  list = screeningList();
  api.on("GET", LIST_PATH, () => Response.json(list));
  api.on("GET", RUBRIC_PATH, () => Response.json(rubricView({ approved: approvedRubric() })));
  vi.mocked(toast.success).mockClear();
});

afterEach(() => {
  vi.useRealTimers();
});

async function openPanel(viewer: Viewer = recruiter("hr")) {
  await act(async () => {
    render(<ScreeningPanel />, { wrapper: pageWrapper(withClock(testQueryClient()), viewer) });
  });
}

function progress(): HTMLElement {
  return screen.getByRole("progressbar", { name: "Screening progress" });
}

function candidates(): string[] {
  return screen.getAllByTestId("screening-candidate").map((link) => link.textContent);
}

describe("the screening page", () => {
  it("names the approved revision it screens against", async () => {
    await openPanel();
    const line = await screen.findByTestId("screening-rubric");
    expect(line.textContent).toBe("Screening against Revision 1 of the rubric, approved by Rohan Kulkarni: 5 criteria.");
    expect(screen.getByRole("link", { name: "Revision 1 of the rubric" }).getAttribute("href")).toBe(`/app/recruiting/jobs/${JOB_ID}/rubric`);
  });

  it("screens every applicant who can be, follows the batch every 2 seconds, then shows the ranking", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const polls = [batch({ status: "running", done: 9, failed: 1, started_at: NOW }), batch({ status: "done", done: 20, started_at: NOW, finished_at: NOW })];
    api.on("POST", LIST_PATH, () => Response.json(batch(), { status: 202 }));
    api.on("GET", BATCH_PATH, () => Response.json(polls.shift() ?? batch({ status: "done", done: 20 })));
    await openPanel();

    expect(await screen.findByText("Nobody has been screened yet.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Screen 20 applicants" }));

    await waitFor(() => expect(progress().getAttribute("aria-valuetext")).toBe("Waiting to start…"));
    const [request] = api.sent("POST", LIST_PATH);
    expect(request?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(await request?.json()).toEqual({});
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Screen 20 applicants" }).disabled).toBe(true);
    expect(screen.getByText("The ranking appears here when the screening finishes.")).toBeTruthy();

    await act(async () => {
      vi.advanceTimersByTime(2_000);
    });
    await waitFor(() => expect(progress().getAttribute("aria-valuenow")).toBe("50"));
    expect(progress().getAttribute("aria-valuetext")).toBe("Screening 11 of 20…");

    list = screeningList({ batch: batch({ status: "done", done: 20, finished_at: NOW }), eligible: 0, items: RANKED });
    await act(async () => {
      vi.advanceTimersByTime(2_000);
    });
    await waitFor(() => expect(candidates()).toEqual(["Ira Shah", "Tara Menon"]));
    expect(progress().getAttribute("aria-valuetext")).toBe("Screened 20 applicants");
    expect(api.sent("GET", BATCH_PATH)).toHaveLength(2);
    expect(screen.getByText("No applicant has a resume ready to screen yet.")).toBeTruthy();
  });

  it("waits for an approved rubric, with the way to it", async () => {
    api.on("GET", RUBRIC_PATH, () => Response.json(rubricView()));
    await openPanel();

    expect((await screen.findByTestId("screening-rubric")).textContent).toBe("Screening needs an approved rubric first. Go to the rubric");
    expect(screen.getByRole("link", { name: "Go to the rubric" }).getAttribute("href")).toBe(`/app/recruiting/jobs/${JOB_ID}/rubric`);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Screen 20 applicants" }).disabled).toBe(true);
  });

  it("turns blind mode on, and the ranking reads the applicants' labels instead of their names", async () => {
    list = screeningList({ items: RANKED });
    api.on("PUT", SETTINGS_PATH, () => Response.json({ blind_screening: true }));
    await openPanel();

    const toggle = await screen.findByRole("switch", { name: BLIND_LABEL });
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect(candidates()).toEqual(["Ira Shah", "Tara Menon"]);

    list = screeningList({ blind: true, items: [summary("s2", "Candidate 01", "2.60"), summary("s1", "Candidate 02", "2.40")] });
    fireEvent.click(toggle);

    await waitFor(() => expect(screen.getByRole("switch", { name: BLIND_LABEL }).getAttribute("aria-checked")).toBe("true"));
    const [change] = api.sent("PUT", SETTINGS_PATH);
    expect(await change?.json()).toEqual({ blind_screening: true });
    expect(candidates()).toEqual(["Candidate 01", "Candidate 02"]);
    expect(document.body.textContent).not.toMatch(/Ira Shah|Tara Menon/);
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Blind mode turned on");
  });

  it("screens the rest after a partial batch: only the applicants whose screening failed", async () => {
    list = screeningList({
      batch: batch({ status: "partial", total: 3, done: 2, failed: 1, finished_at: NOW }),
      eligible: 1,
      items: [...RANKED, summary("s3", "Dev Rao", null)],
    });
    api.on("POST", LIST_PATH, () => Response.json(batch({ id: "batch-2", total: 1 }), { status: 202 }));
    await openPanel();

    expect((await screen.findByRole("progressbar", { name: "Screening progress" })).getAttribute("aria-valuetext")).toBe("Screened 2 of 3; 1 could not be screened");
    fireEvent.click(screen.getByRole("button", { name: "Screen the rest (1)" }));

    await waitFor(() => expect(api.sent("POST", LIST_PATH)).toHaveLength(1));
    const [request] = api.sent("POST", LIST_PATH);
    expect(await request?.json()).toEqual({ application_ids: ["app-s3"] });
  });

  it("says why a screening could not start, and reads the page again", async () => {
    api.on("POST", LIST_PATH, () => problemResponse(409, "screening-in-progress", "A screening of this job is already running."));
    await openPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Screen 20 applicants" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    await waitFor(() => expect(api.sent("GET", LIST_PATH)).toHaveLength(2));
  });

  it("lets a hiring manager read the ranking without screening or changing blind mode", async () => {
    list = screeningList({ items: RANKED });
    await openPanel(recruiter("manager", "Arjun Mehta"));

    expect((await screen.findByRole("switch", { name: BLIND_LABEL })).hasAttribute("disabled")).toBe(true);
    expect(screen.queryByTestId("start-screening")).toBeNull();
    expect(candidates()).toEqual(["Ira Shah", "Tara Menon"]);
  });

  it("refuses people outside hiring", async () => {
    await act(async () => {
      render(<ScreeningView />, { wrapper: pageWrapper(testQueryClient(), recruiter("employee", "Kiran Dutta")) });
    });
    expect(screen.getByText("AI screening is for HR, admins and the job's hiring manager.")).toBeTruthy();
    expect(api.requests).toHaveLength(0);
  });
});
