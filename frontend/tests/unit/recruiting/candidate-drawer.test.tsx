import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CandidateDrawer } from "@/components/recruiting/candidate/candidate-drawer";
import { toApplicationView } from "@/lib/recruiting/mappers";
import type { ApplicationView, MoveChoice } from "@/lib/recruiting/types";

import { TODAY, applicationSource, movesFor } from "../../support/recruiting";
import { fakeApi, problemResponse, testQueryClient, withClock, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

// The interview, scorecard and offer panels belong to another part of the app: the drawer is tested for mounting them with the right props.
vi.mock("@/components/recruiting/interviews/interview-panel", async () => ({ InterviewPanel: (await import("../../support/recruiting")).propsProbe("interview-panel") }));
vi.mock("@/components/recruiting/scorecards/scorecards-panel", async () => ({ ScorecardsPanel: (await import("../../support/recruiting")).propsProbe("scorecards-panel") }));
vi.mock("@/components/recruiting/offers/offer-panel", async () => ({ OfferPanel: (await import("../../support/recruiting")).propsProbe("offer-panel") }));

interface Options {
  application?: ApplicationView;
  /** The viewer holds compensation.write and recruiting.manage, as HR does. */
  hr?: boolean;
  /** Left out, it follows `hr`. */
  canHire?: boolean;
  onMove?: (choice: MoveChoice) => void;
  onHire?: () => void;
}

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
});

function openDrawer({ application = toApplicationView(applicationSource()), hr = true, canHire = hr, onMove = vi.fn(), onHire = vi.fn() }: Options = {}): HTMLElement {
  render(
    <QueryClientProvider client={withClock(testQueryClient())}>
      <CandidateDrawer
        application={application}
        day={TODAY}
        canSchedule
        canManageOffers={hr}
        canHire={canHire}
        canEditCandidate={hr}
        canReplaceResume={hr}
        onMove={onMove}
        onHire={onHire}
        onClose={vi.fn()}
      />
    </QueryClientProvider>,
  );
  return screen.getByRole("dialog", { name: application.candidate.name });
}

function descriptionOf(element: HTMLElement): string {
  return document.getElementById(element.getAttribute("aria-describedby") ?? "")?.textContent ?? "";
}

function propsOf(testId: string): unknown {
  return JSON.parse(screen.getByTestId(testId).textContent ?? "null");
}

describe("the candidate drawer", () => {
  it("opens on the profile, under the job, with the stage and how long it has been there", () => {
    const drawer = openDrawer();

    expect(descriptionOf(drawer)).toBe("In Screening for 4 days.");
    expect(within(drawer).getByText("Senior Backend Engineer")).toBeTruthy();
    expect(within(drawer).getByTestId("stage-badge").textContent).toBe("Screening");
    expect(within(drawer).getByRole("tablist", { name: "About Ira Kulkarni" })).toBeTruthy();
    expect(within(drawer).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Profile", "Resume", "Timeline", "Interviews", "Scorecards", "Offer"]);

    const profile = within(drawer).getByRole("tabpanel");
    expect(within(profile).getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent)).toEqual(["Contact and application", "Cover note", "Other applications"]);
    expect(within(profile).getByRole("link", { name: "ira.kulkarni@mail.example.com" }).getAttribute("href")).toBe("mailto:ira.kulkarni@mail.example.com");
    expect(within(profile).getByText("Pune")).toBeTruthy();
    expect(within(profile).getByText("1 Dec 2026")).toBeTruthy();
    expect(within(profile).getByText("Referral from Priya Nair")).toBeTruthy();
    expect(within(profile).getByText(/I have run payment services for four years/)).toBeTruthy();
    expect(within(profile).getByText("None that you can see.")).toBeTruthy();
  });

  it("mounts the interview, scorecard and offer panels with their props, one tab at a time", () => {
    const drawer = openDrawer();

    fireEvent.mouseDown(within(drawer).getByRole("tab", { name: "Interviews" }));
    expect(propsOf("interview-panel")).toEqual({ applicationId: "app-ira-kulkarni", canSchedule: true });

    fireEvent.mouseDown(within(drawer).getByRole("tab", { name: "Scorecards" }));
    expect(propsOf("scorecards-panel")).toEqual({ applicationId: "app-ira-kulkarni" });
    expect(screen.queryByTestId("interview-panel")).toBeNull();

    fireEvent.mouseDown(within(drawer).getByRole("tab", { name: "Offer" }));
    expect(propsOf("offer-panel")).toEqual({ applicationId: "app-ira-kulkarni", canManage: true });

    fireEvent.mouseDown(within(drawer).getByRole("tab", { name: "Resume" }));
    expect(within(drawer).getByRole("heading", { level: 3, name: "Resume" })).toBeTruthy();

    fireEvent.mouseDown(within(drawer).getByRole("tab", { name: "Timeline" }));
    expect(within(drawer).getByRole("heading", { level: 3, name: "Timeline" })).toBeTruthy();
  });

  it("reads the timeline when its tab opens, newest first, in company time", async () => {
    const moved = { kind: "moved", reason: null, note: null, interview_id: null, offer_id: null };
    api.on("GET", /^\/recruiting\/applications\/app-ira-kulkarni\/timeline$/, () =>
      Response.json([
        { ...moved, at: "2026-12-01T06:00:00Z", actor: null, from_stage: null, to_stage: "applied" },
        { ...moved, at: "2026-12-06T05:30:00Z", actor: { id: "user-meera-iyer", name: "Meera Iyer" }, from_stage: "applied", to_stage: "screening" },
      ]),
    );
    const drawer = openDrawer();
    expect(api.sent("GET", /timeline/)).toHaveLength(0);

    fireEvent.mouseDown(within(drawer).getByRole("tab", { name: "Timeline" }));

    const timeline = await within(drawer).findByRole("list");
    const entries = within(timeline).getAllByRole("listitem").map((entry) => entry.textContent);
    expect(entries[0]).toMatch(/^Moved from Applied to Screening6 Dec, 11:00\s?am · Meera Iyer$/);
    expect(entries[1]).toMatch(/^Added to Applied1 Dec, 11:30\s?am$/);
  });

  it("keeps the Offer tab for HR", () => {
    const drawer = openDrawer({ hr: false });

    expect(within(drawer).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Profile", "Resume", "Timeline", "Interviews", "Scorecards"]);
    expect(screen.queryByTestId("offer-panel")).toBeNull();
  });

  it("moves the application from its Move list, says so in the drawer, and gives focus back to Move", async () => {
    const onMove = vi.fn();
    const drawer = openDrawer({ onMove });
    expect(within(drawer).queryByRole("button", { name: "Hire" })).toBeNull();

    fireEvent.click(within(drawer).getByRole("button", { name: "Move" }));
    const list = screen.getByRole("dialog", { name: "Move Ira Kulkarni" });
    expect(within(list).getAllByRole("button", { name: /^(Applied|Interview|Rejected|Withdrawn)/ }).map((button) => button.dataset.stage)).toEqual(["applied", "interview", "rejected", "withdrawn"]);
    fireEvent.click(within(list).getByRole("button", { name: "Interview" }));

    expect(onMove).toHaveBeenCalledWith({ to: "interview", reason: null, note: null });
    expect(screen.queryByRole("dialog", { name: "Move Ira Kulkarni" })).toBeNull();
    expect(within(drawer).getByTestId("drawer-announcement").textContent).toBe("Moved Ira Kulkarni to Interview.");
    await waitFor(() => expect(document.activeElement).toBe(within(drawer).getByRole("button", { name: "Move" })));
  });

  it("offers Hire to HR once the offer is accepted, from the header and from the Move list", async () => {
    let focused: Element | null = null;
    const onHire = vi.fn(() => {
      focused = document.activeElement;
    });
    const application = toApplicationView(applicationSource({ stage: "offer", allowed_moves: movesFor("offer", "hr", { offerAccepted: true }) }));
    const drawer = openDrawer({ application, onHire });

    fireEvent.click(within(drawer).getByRole("button", { name: "Hire" }));
    expect(onHire).toHaveBeenCalledTimes(1);

    fireEvent.click(within(drawer).getByRole("button", { name: "Move" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Move Ira Kulkarni" })).getByRole("button", { name: "Hired, Opens the hire dialog" }));

    await waitFor(() => expect(onHire).toHaveBeenCalledTimes(2));
    expect(focused).toBe(within(drawer).getByRole("button", { name: "Move" }));
  });

  it("keeps Hire from a viewer without compensation.write, even when the offer is accepted", () => {
    const application = toApplicationView(applicationSource({ stage: "offer", allowed_moves: movesFor("offer", "hr", { offerAccepted: true }) }));
    const drawer = openDrawer({ application, canHire: false });

    expect(within(drawer).queryByRole("button", { name: "Hire" })).toBeNull();
  });

  it("says why a closed application was closed, and when", () => {
    const application = toApplicationView(
      applicationSource({
        stage: "rejected",
        stage_entered_at: "2026-12-09T08:00:00Z",
        rejection_reason: "skills_mismatch",
        closed_note: "Strong on payments; the role needs more distributed systems work.",
        allowed_moves: movesFor("rejected", "hr", { closedFrom: "screening" }),
      }),
    );
    const drawer = openDrawer({ application });

    expect(descriptionOf(drawer)).toBe("Rejected on 9 Dec 2026.");
    const closed = within(drawer).getByRole("region", { name: "Why it was rejected" });
    expect(within(closed).getByText("Skills do not match the role")).toBeTruthy();
    expect(within(closed).getByText("Strong on payments; the role needs more distributed systems work.")).toBeTruthy();
  });

  it("shows no Move or Hire to a viewer who may not move the application", () => {
    const drawer = openDrawer({ application: toApplicationView(applicationSource({ allowed_moves: [] })), hr: false });

    expect(within(drawer).queryByRole("button", { name: "Move" })).toBeNull();
    expect(within(drawer).queryByRole("button", { name: "Hire" })).toBeNull();
    expect(within(drawer).getByTestId("stage-badge").textContent).toBe("Screening");
  });

  it("links the candidate's other applications to their pipelines", () => {
    const other = { id: "app-ira-data", requisition_id: "req-data", job_title: "Data Engineer", stage: "interview" as const, applied_at: "2026-11-28T06:00:00Z" };
    const application = toApplicationView(applicationSource({ other_applications: [other] }));
    const drawer = openDrawer({ application });

    const others = within(drawer).getByRole("region", { name: "Other applications" });
    expect(within(others).getByRole("link", { name: "Data Engineer" }).getAttribute("href")).toBe("/app/recruiting/jobs/req-data?application=app-ira-data");
    expect(within(others).getByTestId("stage-badge").textContent).toBe("Interview");
    expect(within(others).getByText("Applied 28 Nov 2026")).toBeTruthy();
  });

  describe("editing the candidate's details", () => {
    const candidatePath = /^\/recruiting\/candidates\/cand-ira-kulkarni$/;
    const saved = { id: "cand-ira-kulkarni", first_name: "Ira", last_name: "Kulkarni", email: "ira.k@mail.example.com", location: null, version: 2 };

    function startEditing(): HTMLElement {
      const drawer = openDrawer();
      fireEvent.click(within(drawer).getByRole("button", { name: "Edit details" }));
      return within(drawer).getByRole("form", { name: "Edit Ira Kulkarni's details" });
    }

    it("sends only what changed, against the version shown, then shows the details again", async () => {
      api.on("PATCH", candidatePath, () => Response.json(saved));
      const form = startEditing();
      await waitFor(() => expect(document.activeElement).toBe(within(form).getByRole("textbox", { name: "First name" })));

      fireEvent.change(within(form).getByRole("textbox", { name: "Email" }), { target: { value: " ira.k@mail.example.com " } });
      fireEvent.change(within(form).getByRole("textbox", { name: "Location (optional)" }), { target: { value: "" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save details" }));

      await waitFor(() => expect(screen.queryByRole("form", { name: "Edit Ira Kulkarni's details" })).toBeNull());
      const [request] = api.sent("PATCH", candidatePath);
      expect(request?.headers.get("If-Match")).toBe('"1"');
      expect(await request?.json()).toEqual({ email: "ira.k@mail.example.com", location: null });
      await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Edit details" })));
    });

    it("checks the details before sending them, and sends nothing when nothing changed", async () => {
      const form = startEditing();

      fireEvent.change(within(form).getByRole("textbox", { name: "First name" }), { target: { value: "" } });
      fireEvent.change(within(form).getByRole("textbox", { name: "Email" }), { target: { value: "ira" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save details" }));
      expect(within(form).getByText("Give their first name.")).toBeTruthy();
      expect(within(form).getByText("Enter a full email address, such as name@example.com.")).toBeTruthy();

      fireEvent.change(within(form).getByRole("textbox", { name: "First name" }), { target: { value: "Ira" } });
      fireEvent.change(within(form).getByRole("textbox", { name: "Email" }), { target: { value: "ira.kulkarni@mail.example.com" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save details" }));
      await waitFor(() => expect(screen.queryByRole("form", { name: "Edit Ira Kulkarni's details" })).toBeNull());
      expect(api.sent("PATCH", candidatePath)).toHaveLength(0);
    });

    it("shows an email another candidate has at the email field", async () => {
      api.on("PATCH", candidatePath, () => problemResponse(409, "candidate-email-taken", "Another candidate has this email address."));
      const form = startEditing();

      fireEvent.change(within(form).getByRole("textbox", { name: "Email" }), { target: { value: "tara.joshi@mail.example.com" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save details" }));

      const email = within(form).getByRole("textbox", { name: "Email" });
      await waitFor(() => expect(email.getAttribute("aria-invalid")).toBe("true"));
      expect(within(form).getByText("Another candidate has this email address.")).toBeTruthy();
      await waitFor(() => expect(document.activeElement).toBe(email));
    });

    it("says when someone else saved first, and keeps the form open to save again", async () => {
      api.on("PATCH", candidatePath, () => problemResponse(412, "precondition-failed"));
      const form = startEditing();

      fireEvent.change(within(form).getByRole("textbox", { name: "Location (optional)" }), { target: { value: "Nashik" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save details" }));

      expect((await within(form).findByRole("alert")).textContent).toMatch(/^Someone else saved first\. This record changed while you were editing\./);
      expect(within(form).getByRole("textbox", { name: "Location (optional)" })).toBeTruthy();
    });

    it("is for HR and admins only", () => {
      const drawer = openDrawer({ hr: false });

      expect(within(drawer).queryByRole("button", { name: "Edit details" })).toBeNull();
    });
  });
});
