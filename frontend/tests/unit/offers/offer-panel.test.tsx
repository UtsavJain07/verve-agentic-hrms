import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OfferPanel } from "@/components/recruiting/offers/offer-panel";
import type { ApplicationStage, Offer } from "@/lib/api/types";

import {
  HR_PERMISSIONS,
  LADDER,
  NOW,
  TEMPLATE_SOURCES,
  answer,
  applicationSource,
  clientWithClock,
  offerSource,
  pageWrapper,
  panelist,
  problem,
  requisitionSource,
  viewerWith,
} from "../../support/interviews";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

const DEPARTMENTS = [
  { id: "dept-eng", name: "Engineering", code: "ENG", head: null, headcount: 30, joining: 0, hue: 4, parent_id: null, version: 1 },
  { id: "dept-sales", name: "Sales", code: "SAL", head: null, headcount: 12, joining: 0, hue: 0, parent_id: null, version: 1 },
];
const OFFICES = [
  { id: "loc-blr", name: "Bengaluru", city: "Bengaluru", headcount: 40, state_code: "KA", timezone: "Asia/Kolkata" },
  { id: "loc-pune", name: "Pune", city: "Pune", headcount: 12, state_code: "MH", timezone: "Asia/Kolkata" },
];

/** The application's offers as the API keeps them. */
let offers: Offer[] = [];
let stage: ApplicationStage = "offer";

const SENT = offerSource("off-1", { status: "sent", sent_at: "2026-12-10T04:20:00Z", sent_by: { id: "user-rohan", name: "Rohan Das" }, version: 2 });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  offers = [];
  stage = "offer";
  api.GET.mockImplementation((path: string) => {
    switch (path) {
      case "/recruiting/offers":
        return answer({ items: offers, next_cursor: null });
      case "/recruiting/applications/{application_id}":
        return answer(applicationSource({ stage }));
      case "/recruiting/requisitions/{requisition_id}":
        return answer(requisitionSource());
      case "/recruiting/offer-templates":
        return answer(TEMPLATE_SOURCES);
      case "/departments":
        return answer(DEPARTMENTS);
      case "/locations":
        return answer(OFFICES);
      case "/grades":
        return answer(LADDER);
      case "/people":
        return answer({ items: [] });
      default:
        return answer(null, 404);
    }
  });
});

afterEach(() => {
  vi.useRealTimers();
});

function renderPanel(canManage = true) {
  render(<OfferPanel applicationId="app-devika" canManage={canManage} />, { wrapper: pageWrapper(clientWithClock(), viewerWith(HR_PERMISSIONS, "Rohan Das")) });
}

function field(container: HTMLElement, label: string): HTMLInputElement | HTMLSelectElement {
  return within(container).getByLabelText<HTMLInputElement | HTMLSelectElement>(label);
}

async function liveOffer(): Promise<HTMLElement> {
  return screen.findByTestId("live-offer");
}

describe("the candidate drawer's offer", () => {
  it("is HR's alone", () => {
    renderPanel(false);
    screen.getByText("Offers, and the pay in them, are handled by HR.");
    expect(api.GET).not.toHaveBeenCalled();
  });

  it("waits for the Offer stage", async () => {
    stage = "interview";
    renderPanel();
    await screen.findByText("An offer is written once the application reaches the Offer stage.");
    expect(screen.queryByRole("button", { name: "Make an offer" })).toBeNull();
  });

  it("writes a new offer from the job's defaults, checks it, and shows the letter the API wrote", async () => {
    api.POST.mockImplementation(() => {
      offers = [offerSource("off-1", { grade: "L2" })];
      return answer(offers[0], 201);
    });
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Make an offer" }));
    const composer = await screen.findByTestId("offer-composer");
    within(composer).getByRole("heading", { name: "A new offer for Devika Rao" });
    expect(field(composer, "Letter template").value).toBe("tpl-standard");
    expect(field(composer, "Job title").value).toBe("Backend Engineer");
    expect(field(composer, "Grade").value).toBe("L2");
    expect(within(field(composer, "Grade")).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Choose",
      "L2 · Professional",
      "L3 · Senior",
    ]);
    expect(field(composer, "Department").value).toBe("dept-eng");
    expect(field(composer, "Office").value).toBe("loc-blr");
    expect(composer.textContent).toContain("Meera Iyer");
    expect(field(composer, "Start date").value).toBe("2027-01-11");
    expect(field(composer, "Answer by").value).toBe("2026-12-17");

    fireEvent.click(within(composer).getByRole("button", { name: "Save draft" }));
    within(composer).getByText("Enter the annual CTC in rupees.");
    expect(document.activeElement).toBe(field(composer, "Annual CTC"));
    expect(api.POST).not.toHaveBeenCalled();

    fireEvent.change(field(composer, "Annual CTC"), { target: { value: "1850000" } });
    fireEvent.click(within(composer).getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(api.POST).toHaveBeenCalledTimes(1));
    expect(api.POST).toHaveBeenCalledWith("/recruiting/offers", {
      params: { header: { "Idempotency-Key": expect.any(String) } },
      body: {
        application_id: "app-devika",
        template_id: "tpl-standard",
        title: "Backend Engineer",
        grade: "L2",
        department_id: "dept-eng",
        location_id: "loc-blr",
        manager_id: panelist("Meera Iyer").id,
        employment_type: "full_time",
        start_date: "2027-01-11",
        annual_ctc: "1850000.00",
        expires_on: "2026-12-17",
      },
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Draft offer saved for Devika Rao. Check the letter, then send it."));

    const live = await liveOffer();
    expect(live.textContent).toContain("Draft");
    expect(live.textContent).toContain("₹18,50,000 a year, about ₹1,54,167 a month.");
    expect(within(live).getByRole("article", { name: "Offer letter" }).textContent).toContain("The letter as last saved.");
    expect(within(live).getAllByRole("button").map((button) => button.textContent)).toEqual(["Edit draft", "Send offer", "Withdraw offer"]);
  });

  it("puts a refusal about the grade beside the grade", async () => {
    api.POST.mockImplementation(() => problem("grade-band-invalid", 422, "L3 is the highest grade this job offers."));
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Make an offer" }));
    const composer = await screen.findByTestId("offer-composer");
    fireEvent.change(field(composer, "Annual CTC"), { target: { value: "18,50,000" } });
    fireEvent.click(within(composer).getByRole("button", { name: "Save draft" }));
    await within(composer).findByText("L3 is the highest grade this job offers.");
    expect(field(composer, "Grade").getAttribute("aria-invalid")).toBe("true");
    expect(within(composer).queryByRole("alert")).toBeNull();
  });

  it("edits a draft, sending only what changed against the version it was opened on", async () => {
    offers = [offerSource("off-1")];
    api.PATCH.mockImplementation(() => {
      offers = [offerSource("off-1", { annual_ctc: "1900000.00", version: 2 })];
      return answer(offers[0]);
    });
    renderPanel();
    fireEvent.click(within(await liveOffer()).getByRole("button", { name: "Edit draft" }));
    const composer = await screen.findByTestId("offer-composer");
    within(composer).getByRole("heading", { name: "Edit the draft offer" });
    expect(field(composer, "Annual CTC").value).toBe("18,50,000");
    fireEvent.change(field(composer, "Annual CTC"), { target: { value: "19,00,000" } });
    fireEvent.click(within(composer).getByRole("button", { name: "Save draft" }));
    await waitFor(() =>
      expect(api.PATCH).toHaveBeenCalledWith("/recruiting/offers/{offer_id}", {
        params: { path: { offer_id: "off-1" }, header: { "If-Match": '"1"' } },
        body: { annual_ctc: "1900000.00" },
      }),
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Draft offer saved. The letter has been written again."));
    expect((await liveOffer()).textContent).toContain("₹19,00,000 a year");
  });

  it("sends a draft once confirmed, freezing the letter", async () => {
    offers = [offerSource("off-1")];
    api.POST.mockImplementation(() => {
      offers = [SENT];
      return answer(SENT);
    });
    renderPanel();
    fireEvent.click(within(await liveOffer()).getByRole("button", { name: "Send offer" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Send the offer to Devika Rao?" });
    await act(async () => fireEvent.click(within(confirm).getByRole("button", { name: "Send offer" })));
    expect(api.POST).toHaveBeenCalledWith("/recruiting/offers/{offer_id}/send", { params: { path: { offer_id: "off-1" }, header: { "If-Match": '"1"' } } });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Offer sent to Devika Rao."));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());

    const live = await liveOffer();
    await waitFor(() => expect(live.textContent).toContain("Sent by Rohan Das on Thu 10 Dec. The answer is due by Thu 17 Dec."));
    expect(within(live).getByRole("article", { name: "Offer letter" }).textContent).toContain("The letter as sent. A sent letter never changes.");
    expect(within(live).getAllByRole("button").map((button) => button.textContent)).toEqual(["Record acceptance", "Record decline", "Withdraw offer"]);
  });

  it("says why a step was refused, and reads the offer again", async () => {
    offers = [offerSource("off-1")];
    api.POST.mockImplementation(() => problem("offer-state", 409, "The offer was withdrawn a moment ago."));
    renderPanel();
    fireEvent.click(within(await liveOffer()).getByRole("button", { name: "Send offer" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Send the offer to Devika Rao?" });
    const before = api.GET.mock.calls.filter(([path]) => path === "/recruiting/offers").length;
    await act(async () => fireEvent.click(within(confirm).getByRole("button", { name: "Send offer" })));
    expect((await within(confirm).findByRole("alert")).textContent).toBe("The offer has moved on. The offer was withdrawn a moment ago.");
    await waitFor(() => expect(api.GET.mock.calls.filter(([path]) => path === "/recruiting/offers").length).toBeGreaterThan(before));
  });

  it("records the candidate's acceptance once confirmed", async () => {
    offers = [SENT];
    api.POST.mockImplementation(() => {
      offers = [{ ...SENT, status: "accepted", decided_at: "2026-12-10T04:25:00Z", decided_by: { id: "user-rohan", name: "Rohan Das" }, version: 3 }];
      return answer(offers[0]);
    });
    renderPanel();
    fireEvent.click(within(await liveOffer()).getByRole("button", { name: "Record acceptance" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Record Devika Rao's acceptance?" });
    await act(async () => fireEvent.click(within(confirm).getByRole("button", { name: "Record acceptance" })));
    expect(api.POST).toHaveBeenCalledWith("/recruiting/offers/{offer_id}/accept", { params: { path: { offer_id: "off-1" }, header: { "If-Match": '"2"' } } });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Recorded Devika Rao's acceptance."));
    const live = await liveOffer();
    await waitFor(() => expect(live.textContent).toContain("Accepted on Thu 10 Dec, recorded by Rohan Das."));
    expect(within(live).getAllByRole("button").map((button) => button.textContent)).toEqual(["Withdraw offer"]);
  });

  it("records a decline with the reason from the list and the candidate's words", async () => {
    offers = [SENT];
    api.POST.mockImplementation(() => {
      offers = [
        {
          ...SENT,
          status: "declined",
          decided_at: "2026-12-10T04:25:00Z",
          decline_reason: "compensation",
          decline_note: "Wanted more for the move.",
          version: 3,
        },
      ];
      return answer(offers[0]);
    });
    renderPanel();
    fireEvent.click(within(await liveOffer()).getByRole("button", { name: "Record decline" }));
    const dialog = await screen.findByRole("dialog", { name: "Record Devika Rao's decline?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Record decline" }));
    within(dialog).getByText("Choose the reason the candidate gave.");
    expect(document.activeElement).toBe(field(dialog, "Reason"));
    expect(api.POST).not.toHaveBeenCalled();

    fireEvent.change(field(dialog, "Reason"), { target: { value: "compensation" } });
    fireEvent.change(field(dialog, "Note (optional)"), { target: { value: " Wanted more for the move. " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Record decline" }));
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith("/recruiting/offers/{offer_id}/decline", {
        params: { path: { offer_id: "off-1" }, header: { "If-Match": '"2"' } },
        body: { reason: "compensation", note: "Wanted more for the move." },
      }),
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Recorded Devika Rao's decline."));

    await screen.findByText("The last offer ended. Make another, or close the application.");
    screen.getByRole("button", { name: "Make another offer" });
    const earlier = screen.getByTestId("past-offer");
    expect(earlier.textContent).toContain("Declined on Thu 10 Dec: the pay.");
    expect(earlier.textContent).toContain("“Wanted more for the move.”");
  });

  it("leaves out an empty note when recording a decline", async () => {
    offers = [SENT];
    api.POST.mockImplementation(() => answer({ ...SENT, status: "declined", decline_reason: "no_response" }));
    renderPanel();
    fireEvent.click(within(await liveOffer()).getByRole("button", { name: "Record decline" }));
    const dialog = await screen.findByRole("dialog", { name: "Record Devika Rao's decline?" });
    fireEvent.change(field(dialog, "Reason"), { target: { value: "no_response" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Record decline" }));
    await waitFor(() => expect(api.POST).toHaveBeenCalledTimes(1));
    expect(api.POST.mock.lastCall?.[1].body).toEqual({ reason: "no_response" });
  });

  it("withdraws an offer with the reason kept on it", async () => {
    offers = [offerSource("off-1")];
    api.POST.mockImplementation(() => {
      offers = [offerSource("off-1", { status: "withdrawn", withdraw_reason: "The opening was filled.", version: 2 })];
      return answer(offers[0]);
    });
    renderPanel();
    fireEvent.click(within(await liveOffer()).getByRole("button", { name: "Withdraw offer" }));
    const dialog = await screen.findByRole("dialog", { name: "Withdraw the offer to Devika Rao?" });
    expect(dialog.textContent).toContain("The draft is set aside and never sent. Another offer can follow.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Withdraw offer" }));
    within(dialog).getByText("Give the reason, for the record.");
    fireEvent.change(field(dialog, "Reason"), { target: { value: "The opening was filled." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Withdraw offer" }));
    await waitFor(() =>
      expect(api.POST).toHaveBeenCalledWith("/recruiting/offers/{offer_id}/withdraw", {
        params: { path: { offer_id: "off-1" }, header: { "If-Match": '"1"' } },
        body: { reason: "The opening was filled." },
      }),
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Withdrew the offer to Devika Rao."));
    expect((await screen.findByTestId("past-offer")).textContent).toContain("Withdrawn: “The opening was filled.”");
  });

  it("leaves an accepted offer alone once the candidate is hired", async () => {
    stage = "hired";
    offers = [{ ...SENT, status: "accepted", decided_at: "2026-12-10T04:25:00Z", decided_by: { id: "user-rohan", name: "Rohan Das" } }];
    renderPanel();
    const live = await liveOffer();
    expect(within(live).queryAllByRole("button")).toHaveLength(0);
    expect(screen.queryByTestId("offer-actions")).toBeNull();
  });

  it("marks a sent offer that is past its answer date", async () => {
    offers = [{ ...SENT, expired: true }];
    renderPanel();
    expect((await liveOffer()).textContent).toContain("Past its answer date");
  });
});
