import { describe, expect, it } from "vitest";

import {
  DECLINE_REASONS,
  OFFER_STATUS,
  canMakeOffer,
  firstOfferProblem,
  gradesInBand,
  isExpired,
  newOfferForm,
  offerActions,
  offerChanges,
  offerCreateBody,
  offerProblems,
  offerTerms,
  templateFor,
  type OfferTermsBody,
} from "@/lib/recruiting/offers";

import { LADDER, TEMPLATES, TODAY, offerDefaults, offerForm, panelist } from "../../support/interviews";

describe("a new offer", () => {
  it("starts from the job's terms, a start about a month away and a week to answer", () => {
    expect(newOfferForm(offerDefaults(), TEMPLATES, TODAY)).toEqual(offerForm({ grade: "L2", annualCtc: "" }));
  });

  it("starts on a working day", () => {
    // Thirty days from Thursday 10 December is Saturday 9 January: the start moves to Monday.
    expect(newOfferForm(offerDefaults(), TEMPLATES, TODAY).startDate).toBe("2027-01-11");
    expect(newOfferForm(offerDefaults(), TEMPLATES, "2026-12-14").startDate).toBe("2027-01-13");
  });

  it("leaves out what the job does not say", () => {
    const form = newOfferForm(offerDefaults({ gradeFrom: null, gradeTo: null, hiringManager: null }), [], TODAY);
    expect(form.grade).toBe("");
    expect(form.manager).toBeNull();
    expect(form.templateId).toBe("");
  });

  it("picks the template written for the kind of employment, else one for any", () => {
    expect(templateFor(TEMPLATES, "intern")?.id).toBe("tpl-intern");
    expect(templateFor(TEMPLATES, "full_time")?.id).toBe("tpl-standard");
    expect(templateFor([{ id: "tpl-contract", name: "Contract offer", employmentType: "contract" }], "full_time")?.id).toBe("tpl-contract");
    expect(templateFor([], "full_time")).toBeNull();
  });

  it("offers the ladder's grades within the job's range, lowest first", () => {
    const codes = (from: string | null, to: string | null) => gradesInBand(LADDER, from, to).map((grade) => grade.code);
    expect(codes("L2", "L3")).toEqual(["L2", "L3"]);
    expect(codes(null, null)).toEqual(["L1", "L2", "L3", "L4", "L5"]);
    expect(codes("L4", null)).toEqual(["L4", "L5"]);
    expect(codes("L9", "L2")).toEqual(["L1", "L2"]);
    expect(gradesInBand([], "L2", "L3")).toEqual([]);
  });
});

describe("checking an offer before it is saved", () => {
  it("finds nothing wrong with a complete offer", () => {
    expect(offerProblems(offerForm(), TODAY)).toEqual({});
    expect(offerProblems(offerForm({ manager: null }), TODAY)).toEqual({});
  });

  it("asks for the template, the role and the CTC", () => {
    expect(offerProblems(offerForm({ templateId: "", title: " ", grade: "", departmentId: "", locationId: "", annualCtc: "" }), TODAY)).toEqual({
      templateId: "Choose the letter template.",
      title: "Give the job title.",
      grade: "Choose the grade.",
      departmentId: "Choose the department.",
      locationId: "Choose the office.",
      annualCtc: "Enter the annual CTC in rupees.",
    });
    expect(offerProblems(offerForm({ title: "x".repeat(121), grade: "x".repeat(21), annualCtc: "0" }), TODAY)).toEqual({
      title: "Keep the title to 120 characters or fewer.",
      grade: "Keep the grade to 20 characters or fewer.",
      annualCtc: "The CTC must be more than zero.",
    });
    expect(offerProblems(offerForm({ title: "x".repeat(120), grade: "x".repeat(20) }), TODAY)).toEqual({});
  });

  it("wants the answer by today or later, and on or before the start", () => {
    expect(offerProblems(offerForm({ startDate: "", expiresOn: "" }), TODAY)).toEqual({
      startDate: "Choose the start date.",
      expiresOn: "Choose the day the offer expires.",
    });
    expect(offerProblems(offerForm({ expiresOn: "2026-12-09" }), TODAY)).toEqual({ expiresOn: "The offer cannot expire in the past." });
    expect(offerProblems(offerForm({ startDate: "2026-12-16" }), TODAY)).toEqual({ expiresOn: "The offer must expire on or before the start date." });
    expect(offerProblems(offerForm({ startDate: "2026-12-09", expiresOn: TODAY }), TODAY)).toEqual({
      startDate: "The start date cannot be in the past.",
      expiresOn: "The offer must expire on or before the start date.",
    });
    expect(offerProblems(offerForm({ expiresOn: TODAY }), TODAY)).toEqual({});
    expect(offerProblems(offerForm({ startDate: "2026-12-17", expiresOn: "2026-12-17" }), TODAY)).toEqual({});
  });

  it("names the first problem in the order the form shows its fields", () => {
    expect(firstOfferProblem(offerProblems(offerForm({ expiresOn: "", annualCtc: "", grade: "" }), TODAY))).toBe("grade");
    expect(firstOfferProblem(offerProblems(offerForm({ expiresOn: "", annualCtc: "" }), TODAY))).toBe("annualCtc");
    expect(firstOfferProblem({})).toBeNull();
  });
});

describe("the terms the API takes", () => {
  const terms: OfferTermsBody = {
    template_id: "tpl-standard",
    title: "Backend Engineer",
    grade: "L3",
    department_id: "dept-eng",
    location_id: "loc-blr",
    manager_id: panelist("Meera Iyer").id,
    employment_type: "full_time",
    start_date: "2027-01-11",
    annual_ctc: "1850000.00",
    expires_on: "2026-12-17",
  };

  it("sends the terms with their own field names, trimmed, and the CTC as decimal rupees", () => {
    expect(offerTerms(offerForm({ title: "  Backend Engineer ", grade: " L3 ", annualCtc: "₹ 18,50,000" }))).toEqual(terms);
    expect(offerTerms(offerForm({ manager: null }))?.manager_id).toBeNull();
    expect(offerTerms(offerForm({ annualCtc: "eighteen lakh" }))).toBeNull();
  });

  it("adds the application to a new offer", () => {
    expect(offerCreateBody("app-devika", offerForm())).toEqual({ application_id: "app-devika", ...terms });
    expect(offerCreateBody("app-devika", offerForm({ annualCtc: "" }))).toBeNull();
  });

  it("sends only what changed in an edit, with amounts compared as amounts", () => {
    const saved = { ...terms, annual_ctc: "1850000" };
    expect(offerChanges(saved, terms)).toEqual({});
    const edited = offerTerms(offerForm({ title: "Senior Backend Engineer", manager: null, annualCtc: "19,00,000" }))!;
    expect(offerChanges(saved, edited)).toEqual({ title: "Senior Backend Engineer", manager_id: null, annual_ctc: "1900000.00" });
  });
});

describe("where an offer stands", () => {
  it("names its statuses and the API's decline reasons", () => {
    expect(Object.values(OFFER_STATUS).map(({ label }) => label)).toEqual(["Draft", "Sent", "Accepted", "Declined", "Withdrawn"]);
    expect(DECLINE_REASONS.map(({ value }) => value)).toEqual([
      "compensation",
      "accepted_other_offer",
      "location",
      "role_fit",
      "start_date",
      "personal",
      "no_response",
      "other",
    ]);
  });

  it("offers what can happen next", () => {
    expect(offerActions("draft", false)).toEqual(["send", "withdraw"]);
    expect(offerActions("sent", false)).toEqual(["accept", "decline", "withdraw"]);
    expect(offerActions("accepted", false)).toEqual(["withdraw"]);
    expect(offerActions("accepted", true)).toEqual([]);
    expect(offerActions("declined", false)).toEqual([]);
    expect(offerActions("withdrawn", false)).toEqual([]);
  });

  it("shows a sent offer past its answer date as expired, which nothing else does", () => {
    expect(isExpired("sent", "2026-12-09", TODAY)).toBe(true);
    expect(isExpired("sent", TODAY, TODAY)).toBe(false);
    expect(isExpired("draft", "2026-12-09", TODAY)).toBe(false);
    expect(isExpired("accepted", "2026-12-09", TODAY)).toBe(false);
  });

  it("allows another offer only when none is live", () => {
    expect(canMakeOffer([])).toBe(true);
    expect(canMakeOffer(["declined", "withdrawn"])).toBe(true);
    expect(canMakeOffer(["declined", "sent"])).toBe(false);
    expect(canMakeOffer(["draft"])).toBe(false);
    expect(canMakeOffer(["accepted"])).toBe(false);
  });
});
