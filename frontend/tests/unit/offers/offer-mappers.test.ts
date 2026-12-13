import { describe, expect, it } from "vitest";

import { toRequisitionView } from "@/lib/recruiting/mappers";
import {
  annualCtcText,
  declineReasonLabel,
  offerChanges,
  offerDefaultsFrom,
  offerFormFor,
  offerTerms,
  offerTermsOf,
  splitOffers,
  templatesFrom,
  toOfferView,
} from "@/lib/recruiting/offers";

import { TEMPLATE_SOURCES, offerLetter, offerSource, panelist, requisitionSource } from "../../support/interviews";

const MEERA = { id: panelist("Meera Iyer").id, name: "Meera Iyer", tileColor: "", title: null, department: null };

describe("offers from the API", () => {
  it("become the view the panel uses", () => {
    expect(toOfferView(offerSource("off-1"))).toEqual({
      id: "off-1",
      applicationId: "app-devika",
      requisitionId: "req-backend",
      candidateName: "Devika Rao",
      status: "draft",
      templateId: "tpl-standard",
      title: "Backend Engineer",
      grade: "L3",
      departmentId: "dept-eng",
      department: "Engineering",
      locationId: "loc-blr",
      location: "Bengaluru",
      manager: MEERA,
      employmentType: "full_time",
      startDate: "2027-01-11",
      expiresOn: "2026-12-17",
      annualCtc: "1850000.00",
      letter: offerLetter("Devika Rao"),
      expired: false,
      sentAt: null,
      sentBy: null,
      decidedAt: null,
      decidedBy: null,
      declineReason: null,
      declineNote: null,
      withdrawReason: null,
      createdAt: "2026-12-10T04:00:00Z",
      createdBy: "Meera Iyer",
      version: 1,
    });
  });

  it("name who sent and decided, and keep a decline's reason and note", () => {
    const view = toOfferView(
      offerSource("off-2", {
        status: "declined",
        manager: null,
        sent_by: { id: "user-meera", name: "Meera Iyer" },
        sent_at: "2026-12-10T05:00:00Z",
        decided_by: { id: "user-rohan", name: "Rohan Das" },
        decided_at: "2026-12-11T05:00:00Z",
        decline_reason: "compensation",
        decline_note: "Wanted more for the move.",
      }),
    );
    expect(view).toMatchObject({
      manager: null,
      sentBy: "Meera Iyer",
      decidedBy: "Rohan Das",
      declineReason: "compensation",
      declineNote: "Wanted more for the move.",
    });
  });

  it("fill the composer from a draft, the CTC grouped, and tell an unchanged draft apart", () => {
    const view = toOfferView(offerSource("off-1"));
    const form = offerFormFor(view);
    expect(form).toEqual({
      templateId: "tpl-standard",
      title: "Backend Engineer",
      grade: "L3",
      departmentId: "dept-eng",
      locationId: "loc-blr",
      manager: MEERA,
      employmentType: "full_time",
      startDate: "2027-01-11",
      expiresOn: "2026-12-17",
      annualCtc: "18,50,000",
    });
    expect(offerChanges(offerTermsOf(view), offerTerms(form)!)).toEqual({});
    expect(offerChanges(offerTermsOf(view), offerTerms({ ...form, annualCtc: "19,00,000", manager: null })!)).toEqual({
      annual_ctc: "1900000.00",
      manager_id: null,
    });
  });

  it("take a new offer's defaults from its job", () => {
    expect(offerDefaultsFrom(toRequisitionView(requisitionSource()))).toEqual({
      title: "Backend Engineer",
      departmentId: "dept-eng",
      locationId: "loc-blr",
      employmentType: "full_time",
      gradeFrom: "L2",
      gradeTo: "L3",
      hiringManager: MEERA,
    });
  });

  it("offer only the active templates", () => {
    expect(templatesFrom(TEMPLATE_SOURCES)).toEqual([
      { id: "tpl-standard", name: "Standard offer", employmentType: null },
      { id: "tpl-intern", name: "Internship offer", employmentType: "intern" },
    ]);
  });

  it("find the offer in progress and the earlier ones that ended, newest first", () => {
    const declined = toOfferView(offerSource("off-old", { status: "declined", created_at: "2026-12-01T04:00:00Z" }));
    const withdrawn = toOfferView(offerSource("off-older", { status: "withdrawn", created_at: "2026-11-20T04:00:00Z" }));
    const draft = toOfferView(offerSource("off-new"));
    expect(splitOffers([withdrawn, draft, declined])).toEqual({ live: draft, past: [declined, withdrawn] });
    expect(splitOffers([withdrawn, declined])).toEqual({ live: null, past: [declined, withdrawn] });
    expect(splitOffers([])).toEqual({ live: null, past: [] });
  });

  it("word decline reasons and amounts", () => {
    expect(declineReasonLabel("compensation")).toBe("The pay");
    expect(declineReasonLabel("accepted_other_offer")).toBe("Took another offer");
    expect(annualCtcText("1850000.00")).toBe("₹18,50,000 a year");
  });
});
