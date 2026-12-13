import { describe, expect, it } from "vitest";

import { applicationFormData, candidateFieldFor, candidateFormSchema, emptyCandidateForm, resumeProblem, toApplicationFields } from "@/lib/recruiting/candidate-form";
import { toTimelineEntryView } from "@/lib/recruiting/mappers";
import { newestFirst, timelineText } from "@/lib/recruiting/timeline";
import type { TimelineEntry } from "@/lib/api/types";

const PRIYA = { id: "emp-priya-nair", name: "Priya Nair", code: "VRV-0002", title: "Senior Engineer", tile_color: "#3c8c64" };

function issues(values: Parameters<typeof candidateFormSchema.safeParse>[0]): [string, string][] {
  const result = candidateFormSchema.safeParse(values);
  return result.success ? [] : result.error.issues.map((issue) => [String(issue.path[0]), issue.message]);
}

describe("the add-candidate form", () => {
  it("names every missing field", () => {
    expect(issues(emptyCandidateForm())).toEqual([
      ["first_name", "Give their first name."],
      ["last_name", "Give their last name."],
      ["email", "Give their email address."],
    ]);
  });

  it("wants a full email address and keeps to the API's lengths", () => {
    const filled = { ...emptyCandidateForm(), first_name: "Ira", last_name: "Kulkarni", email: "ira.kulkarni" };
    expect(issues(filled)).toEqual([["email", "Enter a full email address, such as name@example.com."]]);
    expect(issues({ ...filled, email: "ira.kulkarni@mail.example.com", location: "x".repeat(81) })).toEqual([["location", "Keep the location to 80 characters or fewer."]]);
    expect(issues({ ...filled, email: "ira.kulkarni@mail.example.com", cover_note: "x".repeat(2001) })).toEqual([["cover_note", "Keep the cover note to 2,000 characters or fewer."]]);
  });

  it("sends the referrer only for a referral, and leaves empty fields out", () => {
    const values = candidateFormSchema.parse({ ...emptyCandidateForm(), first_name: " Ira ", last_name: "Kulkarni", email: "ira.kulkarni@mail.example.com", source: "referral", referred_by: PRIYA });
    expect(toApplicationFields(values)).toEqual({
      first_name: "Ira",
      last_name: "Kulkarni",
      email: "ira.kulkarni@mail.example.com",
      location: null,
      source: "referral",
      referred_by: "emp-priya-nair",
      cover_note: null,
    });
    expect(toApplicationFields({ ...values, source: "agency" }).referred_by).toBeNull();
  });

  it("builds the multipart body: the fields with values, then the file", () => {
    const resume = new File(["%PDF-1.7"], "ira-kulkarni.pdf", { type: "application/pdf" });
    const fields = { first_name: "Ira", last_name: "Kulkarni", email: "ira.kulkarni@mail.example.com", location: null, source: "sourced" as const, referred_by: null, cover_note: null };
    const form = applicationFormData(fields, resume);
    expect([...form.keys()]).toEqual(["first_name", "last_name", "email", "source", "resume"]);
    expect((form.get("resume") as File).name).toBe("ira-kulkarni.pdf");
  });

  it("checks a resume's type and size before sending it, as a hint", () => {
    expect(resumeProblem(null)).toBeNull();
    expect(resumeProblem(new File(["text"], "notes.txt", { type: "text/plain" }))).toBe("Choose a PDF or a Word (.docx) file.");
    expect(resumeProblem(new File([new Uint8Array(5 * 1024 * 1024 + 1)], "cv.pdf", { type: "application/pdf" }))).toBe("The file is larger than 5 MB. Choose a smaller one.");
    expect(resumeProblem(new File(["word"], "CV.DOCX"))).toBeNull();
  });

  it("puts the API's field problems on the form's fields", () => {
    expect(candidateFieldFor("email")).toBe("email");
    expect(candidateFieldFor("resume")).toBe("resume");
    expect(candidateFieldFor("requisition_id")).toBeNull();
  });
});

function entry(overrides: Partial<TimelineEntry>): TimelineEntry {
  return { kind: "moved", at: "2026-12-06T05:30:00Z", actor: null, from_stage: null, to_stage: null, reason: null, note: null, interview_id: null, offer_id: null, ...overrides };
}

describe("the timeline", () => {
  it("says what happened in words", () => {
    const lines = [
      entry({ to_stage: "applied" }),
      entry({ from_stage: "applied", to_stage: "screening" }),
      entry({ from_stage: "screening", to_stage: "rejected", reason: "skills_mismatch" }),
      entry({ from_stage: "rejected", to_stage: "screening" }),
      entry({ from_stage: "offer", to_stage: "hired" }),
      entry({ kind: "interview_scheduled" }),
      entry({ kind: "scorecard_submitted" }),
      entry({ kind: "offer_accepted" }),
    ].map((source) => timelineText(toTimelineEntryView(source)));
    expect(lines).toEqual([
      "Added to Applied",
      "Moved from Applied to Screening",
      "Rejected: Skills do not match the role",
      "Reopened to Screening",
      "Hired",
      "Interview scheduled",
      "Scorecard submitted",
      "Offer accepted",
    ]);
  });

  it("lists the newest first, keeping the API's order for the same moment", () => {
    const sorted = newestFirst(
      [
        entry({ at: "2026-12-01T06:00:00Z", to_stage: "applied" }),
        entry({ at: "2026-12-06T05:30:00Z", kind: "interview_scheduled" }),
        entry({ at: "2026-12-06T05:30:00Z", kind: "scorecard_submitted" }),
      ].map(toTimelineEntryView),
    );
    expect(sorted.map((line) => line.kind)).toEqual(["interview_scheduled", "scorecard_submitted", "moved"]);
  });
});
