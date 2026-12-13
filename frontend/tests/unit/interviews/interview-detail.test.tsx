import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { InterviewDetail } from "@/components/recruiting/interviews/interview-detail";
import type { Interview, Permission, ScorecardSummary } from "@/lib/api/types";
import { COMPETENCIES } from "@/lib/recruiting/scorecards";
import type { Viewer } from "@/lib/session/viewer";

import {
  HR_PERMISSIONS,
  NOW,
  answer,
  applicationSource,
  clientWithClock,
  interviewSource,
  pageWrapper,
  panelist,
  problem,
  requisitionSource,
  scorecardSource,
  scorecardSummarySource,
  viewerWith,
} from "../../support/interviews";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

/** The resume the API keeps for Devika's application. */
const RESUME = {
  id: "res-devika",
  application_id: "app-devika",
  filename: "devika-rao.pdf",
  content_type: "application/pdf",
  size_bytes: 48_213,
  pages: 2,
  parse_status: "parsed",
  parsed_at: "2026-11-20T05:01:00Z",
  text: "Devika Rao. Backend engineer.",
  text_truncated: false,
  uploaded_by: null,
  version: 1,
} as const;

/** Whether the application has a resume. */
let hasResume = true;

/** Priya, a panelist whose scorecard is still to write. */
const PRIYA = viewerWith(["directory.read", "leave.apply"], "Priya Nair");

/** A manager's permissions: they schedule, but only for the jobs they hire for. */
const MANAGER: Permission[] = ["directory.read", "leave.apply", "leave.approve", "recruiting.read", "recruiting.write"];

let current: Interview;
let summary: ScorecardSummary;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  current = interviewSource("int-1", { my_seat: "open" });
  hasResume = true;
  summary = scorecardSummarySource({ scorecards: [], aggregate: null, hidden_until_submitted: true, awaiting: ["Priya Nair", "Arjun Mehta"] });
  api.GET.mockImplementation((path: string, init: { params?: { path?: { interview_id?: string } } }) => {
    switch (path) {
      case "/recruiting/interviews/{interview_id}":
        return init.params?.path?.interview_id === current.id ? answer(current) : problem("not-found", 404);
      case "/recruiting/applications/{application_id}":
        return answer(applicationSource({ stage: "interview" }));
      case "/recruiting/applications/{application_id}/scorecards":
        return answer(summary);
      case "/recruiting/requisitions/{requisition_id}":
        return answer(requisitionSource());
      case "/recruiting/applications/{application_id}/resume":
        return hasResume ? answer(RESUME) : problem("not-found", 404);
      case "/locations":
        return answer([]);
      case "/availability":
        return answer([]);
      default:
        return answer(null, 404);
    }
  });
});

afterEach(() => {
  vi.useRealTimers();
});

/** Renders the interview's page; it waits for the viewer, so rendering is awaited. */
async function renderDetail(viewer: Viewer = PRIYA, id = "int-1") {
  await act(async () => {
    render(<InterviewDetail id={id} />, { wrapper: pageWrapper(clientWithClock(), viewer) });
  });
}

function section(name: string): HTMLElement {
  return screen.getByRole("region", { name });
}

describe("an interview's page", () => {
  it("says what it is, when in IST and where, with the video call's link", async () => {
    await renderDetail();
    const summaryCard = await screen.findByRole("region", { name: "Technical interview with Devika Rao" });
    expect(summaryCard.textContent).toContain("For Backend Engineer");
    expect(summaryCard.querySelector("time")?.textContent).toBe("Mon 14 Dec, 10:30–11:30 IST");
    const join = within(summaryCard).getByRole("link", { name: /Join the video call/ });
    expect(join.getAttribute("href")).toBe("https://meet.example.com/int-1");
    expect(join.getAttribute("target")).toBe("_blank");
    expect(summaryCard.textContent).toContain("Meera Iyer");
    expect(within(summaryCard).queryByRole("button")).toBeNull();
  });

  it("lets a panelist with an open seat submit their scorecard, then shows the panel's", async () => {
    api.POST.mockImplementation(() => {
      current = { ...current, my_seat: "submitted", version: 2 };
      summary = scorecardSummarySource();
      return answer(scorecardSource("sc-priya", "Priya Nair"), 201);
    });
    await renderDetail();
    const mine = await screen.findByRole("region", { name: "Your scorecard" });
    expect((await screen.findByTestId("scorecards-hidden")).textContent).toContain("Submit yours to see the panel's scorecards.");
    const seats = within(section("Panel")).getAllByTestId("panel-seat");
    expect(seats[0]!.textContent).toContain("Priya Nair (you)");
    expect(seats[0]!.textContent).toContain("Yours to write");

    for (const { label } of COMPETENCIES) {
      fireEvent.click(within(within(mine).getByRole("group", { name: label })).getByRole("radio", { name: "3 Meets the bar" }));
    }
    fireEvent.click(within(within(mine).getByRole("group", { name: "Your recommendation" })).getByRole("radio", { name: "Yes" }));
    fireEvent.change(within(mine).getByLabelText("Notes"), { target: { value: "Clear about the trade-offs." } });
    fireEvent.click(within(mine).getByRole("button", { name: "Submit scorecard" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Submit your scorecard for Devika Rao?" });
    await act(async () => fireEvent.click(within(confirm).getByRole("button", { name: "Submit scorecard" })));

    expect(api.POST).toHaveBeenCalledWith("/recruiting/interviews/{interview_id}/scorecards", {
      params: { path: { interview_id: "int-1" }, header: { "Idempotency-Key": expect.any(String) } },
      body: {
        ratings: { role_skills: 3, problem_solving: 3, communication: 3, collaboration: 3, ownership: 3 },
        recommendation: "yes",
        notes: "Clear about the trade-offs.",
      },
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Scorecard submitted. The panel's scorecards are open to you now."));
    await screen.findByText("Your scorecard is in. It is final: to correct it, send HR a note.");
    await screen.findByRole("region", { name: "The panel's ratings" });
    expect(screen.queryByTestId("scorecards-hidden")).toBeNull();
  });

  it("tells a panelist whose scorecard is in that it is final", async () => {
    current = interviewSource("int-1", { my_seat: "submitted" });
    await renderDetail();
    await screen.findByText("Your scorecard is in. It is final: to correct it, send HR a note.");
    expect(screen.queryByRole("button", { name: "Submit scorecard" })).toBeNull();
  });

  it("gives people who schedule moving and cancelling, and shows each seat's progress to those off the panel", async () => {
    current = interviewSource("int-1", {
      panel: [
        { employee_id: panelist("Priya Nair").id, name: "Priya Nair", title: "Software Engineer", submitted_at: "2026-12-14T07:00:00Z" },
        { employee_id: panelist("Arjun Mehta").id, name: "Arjun Mehta", title: "Software Engineer", submitted_at: null },
      ],
    });
    await renderDetail(viewerWith(HR_PERMISSIONS, "Meera Iyer"));
    const summaryCard = await screen.findByRole("region", { name: "Technical interview with Devika Rao" });
    expect(within(summaryCard).getAllByRole("button").map((button) => button.textContent)).toEqual(["Move", "Cancel interview"]);
    const seats = within(section("Panel")).getAllByTestId("panel-seat");
    expect(seats.map((seat) => seat.textContent)).toEqual([expect.stringContaining("Scorecard in"), expect.stringContaining("Not in yet")]);
    expect(screen.queryByRole("region", { name: "Your scorecard" })).toBeNull();
  });

  it("gives the job's hiring manager moving and cancelling", async () => {
    await renderDetail(viewerWith(MANAGER, "Meera Iyer"));
    const summaryCard = await screen.findByRole("region", { name: "Technical interview with Devika Rao" });
    await within(summaryCard).findByRole("button", { name: "Move" });
    within(summaryCard).getByRole("button", { name: "Cancel interview" });
  });

  it("gives no other manager moving and cancelling", async () => {
    await renderDetail(viewerWith(MANAGER, "Kabir Shah"));
    const summaryCard = await screen.findByRole("region", { name: "Technical interview with Devika Rao" });
    await waitFor(() => expect(api.GET.mock.calls.some(([path]) => path === "/recruiting/requisitions/{requisition_id}")).toBe(true));
    await act(async () => {});
    expect(within(summaryCard).queryByRole("button")).toBeNull();
  });

  it("asks nothing about the job for a panelist who does not schedule", async () => {
    await renderDetail();
    await screen.findByRole("region", { name: "Technical interview with Devika Rao" });
    expect(api.GET.mock.calls.some(([path]) => path === "/recruiting/requisitions/{requisition_id}")).toBe(false);
  });

  it("shows a cancelled interview with its reason, and no scorecard to write", async () => {
    current = interviewSource("int-1", { status: "cancelled", cancel_reason: "The role is on hold.", my_seat: "open" });
    await renderDetail(viewerWith([...HR_PERMISSIONS], "Priya Nair"));
    const summaryCard = await screen.findByRole("region", { name: "Technical interview with Devika Rao" });
    expect(summaryCard.textContent).toContain("Cancelled: “The role is on hold.”");
    expect(within(summaryCard).queryByRole("link")).toBeNull();
    expect(within(summaryCard).queryByRole("button")).toBeNull();
    await screen.findByText("The interview was cancelled, so there is no scorecard to write.");
  });

  it("shows the candidate in brief, with the resume to download", async () => {
    await renderDetail();
    await screen.findByRole("region", { name: "Technical interview with Devika Rao" });
    const candidate = section("Candidate");
    await within(candidate).findByText("devika.rao@mail.example.com");
    expect(within(candidate).getByRole("link", { name: "devika.rao@mail.example.com" }).getAttribute("href")).toBe("mailto:devika.rao@mail.example.com");
    expect(candidate.textContent).toContain("Pune");
    expect(candidate.textContent).toContain("Fri 20 Nov, through the careers page");
    expect(candidate.textContent).toContain("I have built payment APIs for four years.");
    expect((await within(candidate).findByRole("link", { name: "Download the resume" })).getAttribute("href")).toBe(
      "/api/proxy/recruiting/applications/app-devika/resume/file",
    );
    expect(within(candidate).queryByText("No resume on file.")).toBeNull();
  });

  it("says quietly when the application has no resume", async () => {
    hasResume = false;
    await renderDetail();
    const candidate = await screen.findByRole("region", { name: "Candidate" });
    await within(candidate).findByText("No resume on file.");
    expect(within(candidate).queryByRole("link", { name: "Download the resume" })).toBeNull();
  });

  it("says when the interview cannot be opened", async () => {
    await renderDetail(PRIYA, "int-unknown");
    await screen.findByRole("heading", { name: "Interview not found" });
    screen.getByText(/an interview is for its panel, the hiring manager and HR/);
    screen.getByRole("link", { name: "Back to the Command Center" });
  });
});
