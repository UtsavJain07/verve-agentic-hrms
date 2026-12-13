import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { InterviewPanel } from "@/components/recruiting/interviews/interview-panel";
import type { ApplicationStage, Interview } from "@/lib/api/types";

import { person } from "../../support/approvals";
import {
  HR_PERMISSIONS,
  NOW,
  answer,
  applicationSource,
  clientWithClock,
  interviewSource,
  ist,
  pageWrapper,
  panelist,
  problem,
  viewerWith,
} from "../../support/interviews";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

const OFFICES = [
  { id: "loc-blr", name: "Bengaluru", city: "Bengaluru", headcount: 40, state_code: "KA", timezone: "Asia/Kolkata" },
  { id: "loc-pune", name: "Pune", city: "Pune", headcount: 12, state_code: "MH", timezone: "Asia/Kolkata" },
];

/** The application's interviews as the API keeps them, earliest first. */
let interviews: Interview[] = [];
let stage: ApplicationStage = "interview";

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  stage = "interview";
  interviews = [
    interviewSource("int-done", {
      kind: "screening_call",
      starts_at: ist("2026-12-09", "11:00"),
      ends_at: ist("2026-12-09", "11:30"),
      status: "completed",
      panel: [{ employee_id: panelist("Priya Nair").id, name: "Priya Nair", title: "Software Engineer", submitted_at: ist("2026-12-09", "12:00") }],
    }),
    interviewSource("int-1"),
  ];
  api.GET.mockImplementation((path: string, init: { params?: { path?: { interview_id?: string }; query?: { q?: string } } }) => {
    switch (path) {
      case "/recruiting/applications/{application_id}/interviews":
        return answer(interviews);
      case "/recruiting/applications/{application_id}":
        return answer(applicationSource({ stage }));
      case "/recruiting/interviews/{interview_id}":
        return answer(interviews.find((item) => item.id === init.params?.path?.interview_id));
      case "/locations":
        return answer(OFFICES);
      case "/availability":
        return answer([]);
      case "/people":
        return answer({ items: [person("Kabir Shah")].filter((card) => card.name.toLowerCase().includes((init.params?.query?.q ?? "").toLowerCase())) });
      default:
        return answer(null, 404);
    }
  });
});

afterEach(() => {
  vi.useRealTimers();
});

function renderPanel(canSchedule = true) {
  render(<InterviewPanel applicationId="app-devika" canSchedule={canSchedule} />, {
    wrapper: pageWrapper(clientWithClock(), viewerWith(HR_PERMISSIONS, "Meera Iyer")),
  });
}

async function row(id: string): Promise<HTMLElement> {
  const rows = await screen.findAllByTestId("application-interview");
  return rows.find((item) => item.dataset.interviewId === id)!;
}

function listCalls(): number {
  return api.GET.mock.calls.filter(([path]) => path === "/recruiting/applications/{application_id}/interviews").length;
}

describe("the candidate drawer's interviews", () => {
  it("lists the application's interviews with their time in IST, the panel and where they stand", async () => {
    renderPanel();
    const rows = await screen.findAllByTestId("application-interview");
    expect(rows.map((item) => item.dataset.interviewId)).toEqual(["int-done", "int-1"]);

    const done = await row("int-done");
    expect(done.textContent).toContain("Screening call, Wed 9 Dec, 11:00–11:30 IST");
    expect(done.textContent).toContain("Panel: Priya Nair (scorecard in)");
    expect(done.textContent).toContain("Completed");
    expect(within(done).queryByRole("button", { name: "Move" })).toBeNull();

    const next = await row("int-1");
    expect(next.textContent).toContain("Technical interview, Mon 14 Dec, 10:30–11:30 IST");
    expect(next.textContent).toContain("Video call");
    expect(next.textContent).toContain("Panel: Priya Nair, Arjun Mehta");
    expect(within(next).getByRole("link", { name: "Open the interview" }).getAttribute("href")).toBe("/app/recruiting/interviews/int-1");
  });

  it("offers scheduling at Screening and Interview, to those who may schedule", async () => {
    renderPanel();
    await screen.findByRole("button", { name: "Schedule interview" });
    expect(within(await row("int-1")).getAllByRole("button").map((button) => button.textContent)).toEqual(["Move", "Cancel interview"]);
  });

  it("says when the application is past interviews", async () => {
    stage = "offer";
    renderPanel();
    await screen.findByText("Interviews are scheduled while the application is at Screening or Interview.");
    expect(screen.queryByRole("button", { name: "Schedule interview" })).toBeNull();
  });

  it("only lists them for people who may not schedule", async () => {
    renderPanel(false);
    expect(within(await row("int-1")).queryAllByRole("button")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Schedule interview" })).toBeNull();
  });

  it("says there are none yet", async () => {
    interviews = [];
    renderPanel();
    await screen.findByText("No interviews yet.");
  });

  it("shows a failure to load, with a way to try again", async () => {
    api.GET.mockImplementation((path: string) =>
      path === "/recruiting/applications/{application_id}/interviews" ? problem("server-error", 500) : answer(applicationSource()),
    );
    renderPanel();
    const alert = await screen.findByRole("alert");
    within(alert).getByRole("button", { name: "Try again" });
  });

  it("schedules an interview from the drawer, once", async () => {
    api.POST.mockImplementation(() => answer(interviewSource("int-new", { starts_at: "2026-12-11T04:30:00.000Z", ends_at: "2026-12-11T05:30:00.000Z" }), 201));
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Schedule interview" }));
    const dialog = await screen.findByRole("dialog", { name: "Schedule an interview" });
    expect(within(dialog).getByLabelText<HTMLSelectElement>("Kind of interview").value).toBe("technical");
    expect(within(dialog).getByTestId("slot-preview").textContent).toBe("Fri 11 Dec, 10:00–11:00 IST");

    fireEvent.change(within(dialog).getByLabelText("Add the panel"), { target: { value: "Kab" } });
    fireEvent.click(await within(dialog).findByRole("button", { name: /Kabir Shah/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Schedule interview" }));

    await waitFor(() => expect(api.POST).toHaveBeenCalledTimes(1));
    expect(api.POST).toHaveBeenCalledWith("/recruiting/applications/{application_id}/interviews", {
      params: { path: { application_id: "app-devika" }, header: { "Idempotency-Key": expect.any(String) } },
      body: {
        kind: "technical",
        starts_at: "2026-12-11T04:30:00.000Z",
        ends_at: "2026-12-11T05:30:00.000Z",
        mode: "video",
        location_id: null,
        panel: [panelist("Kabir Shah").id],
      },
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Interview scheduled for Fri 11 Dec, 10:00–11:00 IST. The panel has been invited."));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(listCalls()).toBeGreaterThan(1);
  });

  it("moves an interview against the version it was opened on, and reads it again when someone else changed it", async () => {
    let attempts = 0;
    api.PATCH.mockImplementation(() => {
      attempts += 1;
      if (attempts === 1) {
        interviews = interviews.map((item) => (item.id === "int-1" ? { ...item, version: 2 } : item));
        return answer({ type: "urn:verve:problem:precondition-failed", title: "Precondition failed", status: 412 }, 412);
      }
      return answer(interviewSource("int-1", { starts_at: ist("2026-12-14", "11:00"), ends_at: ist("2026-12-14", "12:00"), version: 3 }));
    });
    renderPanel();
    fireEvent.click(within(await row("int-1")).getByRole("button", { name: "Move" }));
    const dialog = await screen.findByRole("dialog", { name: "Move the interview" });
    expect(within(dialog).getByLabelText<HTMLSelectElement>("Kind of interview").disabled).toBe(true);
    fireEvent.change(within(dialog).getByLabelText("Start (IST)"), { target: { value: "11:00" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Move interview" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toContain("Someone else saved first");
    expect(api.PATCH).toHaveBeenLastCalledWith("/recruiting/interviews/{interview_id}", {
      params: { path: { interview_id: "int-1" }, header: { "If-Match": '"1"' } },
      body: {
        starts_at: "2026-12-14T05:30:00.000Z",
        ends_at: "2026-12-14T06:30:00.000Z",
        mode: "video",
        location_id: null,
        panel: [panelist("Priya Nair").id, panelist("Arjun Mehta").id],
      },
    });

    await waitFor(() => expect(api.GET.mock.calls.some(([path]) => path === "/recruiting/interviews/{interview_id}")).toBe(true));
    fireEvent.click(within(dialog).getByRole("button", { name: "Move interview" }));
    await waitFor(() => expect(api.PATCH).toHaveBeenCalledTimes(2));
    expect(api.PATCH.mock.lastCall?.[1].params.header).toEqual({ "If-Match": '"2"' });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Interview moved to Mon 14 Dec, 11:00–12:00 IST. The panel has been told."));
  });

  it("cancels an interview with the reason the panel and the candidate read", async () => {
    api.POST.mockImplementation(() => answer(interviewSource("int-1", { status: "cancelled", cancel_reason: "The role is on hold.", version: 2 })));
    renderPanel();
    fireEvent.click(within(await row("int-1")).getByRole("button", { name: "Cancel interview" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel the technical interview with Devika Rao?" });

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel interview" }));
    within(dialog).getByText("Give the reason: the panel and the candidate read it.");
    expect(document.activeElement).toBe(within(dialog).getByLabelText("Reason"));
    expect(api.POST).not.toHaveBeenCalled();

    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "  The role is on hold. " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel interview" }));
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith("/recruiting/interviews/{interview_id}/cancel", {
        params: { path: { interview_id: "int-1" }, header: { "If-Match": '"1"' } },
        body: { reason: "The role is on hold." },
      }),
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Cancelled the interview with Devika Rao. The panel and the candidate have been told."));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("keeps the cancel dialog open with the reason when the interview has moved on", async () => {
    api.POST.mockImplementation(() => problem("interview-state", 409, "The interview is already completed."));
    renderPanel();
    fireEvent.click(within(await row("int-1")).getByRole("button", { name: "Cancel interview" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel the technical interview with Devika Rao?" });
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "No longer needed." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel interview" }));
    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toBe("This interview has moved on. The interview is already completed.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep the interview" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
