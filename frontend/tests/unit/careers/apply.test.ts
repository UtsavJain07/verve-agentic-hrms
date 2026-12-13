import { describe, expect, it } from "vitest";

import {
  RESUME_MAX_BYTES,
  applyBody,
  applyOutcome,
  applyProblems,
  emptyApplyValues,
  firstProblemField,
  waitText,
} from "@/lib/careers/apply";
import type { Problem } from "@/lib/problem";

import { filledApplication, JOB_ID, resumeFile } from "../../support/careers";

function problem(slug: string, status: number, errors: Problem["errors"] = null): Problem {
  return { type: `urn:verve:problem:${slug}`, title: slug, status, detail: "Refused in a test.", errors };
}

describe("the application form's own checks", () => {
  it("asks for names, an email, a resume and consent, and nothing else", () => {
    expect(Object.keys(applyProblems(emptyApplyValues())).sort()).toEqual(["consent", "email", "first_name", "last_name", "resume"]);
    expect(applyProblems(filledApplication())).toEqual({});
  });

  it("points at the first field to fix, in the order the form shows them", () => {
    expect(firstProblemField(applyProblems(emptyApplyValues()))).toBe("first_name");
    expect(firstProblemField(applyProblems(filledApplication({ email: "", consent: false })))).toBe("email");
    expect(firstProblemField({})).toBeNull();
  });

  it("takes an address with a domain, and nothing longer than the API keeps", () => {
    expect(applyProblems(filledApplication({ email: "tara@example" })).email).toBe("Enter an email address such as name@example.com.");
    expect(applyProblems(filledApplication({ email: "tara fernandes@example.com" })).email).toBeDefined();
    expect(applyProblems(filledApplication({ email: `${"t".repeat(250)}@example.com` })).email).toBeDefined();
    expect(applyProblems(filledApplication({ email: "  tara@mail.example.com  " })).email).toBeUndefined();
  });

  it("takes a PDF or a .docx of at most 5 MiB, and never an empty file", () => {
    expect(applyProblems(filledApplication({ resume: resumeFile("resume.docx", 10) })).resume).toBeUndefined();
    expect(applyProblems(filledApplication({ resume: resumeFile("resume.PDF", RESUME_MAX_BYTES) })).resume).toBeUndefined();
    expect(applyProblems(filledApplication({ resume: resumeFile("resume.pdf", RESUME_MAX_BYTES + 1) })).resume).toBe(
      "That file is larger than 5 MB. Choose a smaller one.",
    );
    expect(applyProblems(filledApplication({ resume: resumeFile("resume.pdf", 0) })).resume).toBe("That file is empty. Choose your resume again.");
    expect(applyProblems(filledApplication({ resume: resumeFile("resume.doc", 10, "application/msword") })).resume).toBe(
      "Choose a PDF, or a Word document saved as .docx.",
    );
  });

  it("keeps names, the location and the cover note within the API's limits", () => {
    const problems = applyProblems(filledApplication({ first_name: "x".repeat(101), last_name: "   ", location: "x".repeat(81), cover_note: "x".repeat(2_001) }));

    expect(problems.first_name).toBe("Keep your first name to 100 characters or fewer.");
    expect(problems.last_name).toBe("Enter your last name.");
    expect(problems.location).toBe("Keep this to 80 characters or fewer.");
    expect(problems.cover_note).toBe("Keep this to 2,000 characters or fewer.");
  });
});

describe("the multipart body", () => {
  it("sends the job, the trimmed details, the resume under its name, consent and the honeypot", () => {
    const resume = resumeFile("tara-fernandes.pdf");
    const body = applyBody(JOB_ID, filledApplication({ first_name: "  Tara ", cover_note: " Keen to help. ", resume }));

    expect(body.get("job_id")).toBe(JOB_ID);
    expect(body.get("first_name")).toBe("Tara");
    expect(body.get("last_name")).toBe("Fernandes");
    expect(body.get("email")).toBe("tara.fernandes@example.com");
    expect(body.get("location")).toBe("Goa");
    expect(body.get("cover_note")).toBe("Keen to help.");
    expect((body.get("resume") as File).name).toBe("tara-fernandes.pdf");
    expect(body.get("consent")).toBe("true");
    expect(body.get("website")).toBe("");
  });

  it("sends exactly the API's fields, optional ones left empty as empty text, and whatever lands in the honeypot", () => {
    const body = applyBody(JOB_ID, filledApplication({ location: " ", cover_note: "", website: "https://spam.example.net" }));

    expect([...body.keys()].sort()).toEqual(["consent", "cover_note", "email", "first_name", "job_id", "last_name", "location", "resume", "website"]);
    expect(body.get("location")).toBe("");
    expect(body.get("cover_note")).toBe("");
    expect(body.get("website")).toBe("https://spam.example.net");
  });
});

describe("what the API's answer means", () => {
  it("takes any 2xx as received, the way the API answers bots and repeats too", () => {
    expect(applyOutcome({ status: 202, problem: null, retryAfterSeconds: null })).toEqual({ kind: "received" });
  });

  it("puts a sandbox refusal on the email field", () => {
    expect(applyOutcome({ status: 422, problem: problem("sandbox-email", 422), retryAfterSeconds: null })).toEqual({
      kind: "invalid",
      problems: { email: "This demo takes made-up addresses only. Use one at example.com, such as name@example.com." },
      alert: null,
    });
  });

  it("puts every refusal of the file on the resume field, the proxy's own 413 included", () => {
    for (const [slug, status] of [
      ["file-too-large", 413],
      ["payload-too-large", 413],
      ["unsupported-file-type", 415],
      ["empty-file", 422],
    ] as const) {
      const outcome = applyOutcome({ status, problem: problem(slug, status), retryAfterSeconds: null });
      expect(outcome.kind === "invalid" && outcome.problems.resume).toBeTruthy();
    }
    expect(applyOutcome({ status: 413, problem: null, retryAfterSeconds: null })).toEqual({
      kind: "invalid",
      problems: { resume: "That file is larger than 5 MB. Choose a smaller one." },
      alert: null,
    });
  });

  it("places the API's field errors on their fields, and the rest above the button", () => {
    const refused = problem("validation-failed", 422, [
      { pointer: "/body/first_name", detail: "First name is required." },
      { pointer: "/body/job_id", detail: "Job id must be a UUID." },
    ]);

    expect(applyOutcome({ status: 422, problem: refused, retryAfterSeconds: null })).toEqual({
      kind: "invalid",
      problems: { first_name: "First name is required." },
      alert: { title: "Some details need another look", detail: "Job id must be a UUID." },
    });
  });

  it("asks kindly to wait when the form's limit is reached, for as long as the API said", () => {
    const outcome = applyOutcome({ status: 429, problem: problem("rate-limited", 429), retryAfterSeconds: 240 });

    expect(outcome.kind).toBe("refused");
    expect(outcome.kind === "refused" && outcome.alert.title).toBe("Please wait a little");
    expect(outcome.kind === "refused" && outcome.alert.detail).toContain("Try again in 4 minutes. What you typed is kept.");
    const unknownWait = applyOutcome({ status: 429, problem: null, retryAfterSeconds: null });
    expect(unknownWait.kind === "refused" && unknownWait.alert.detail).toContain("Try again in a few minutes.");
  });

  it("says when the job closed meanwhile, the connection dropped or the API is away", () => {
    const closed = applyOutcome({ status: 404, problem: problem("not-found", 404), retryAfterSeconds: null });
    const offline = applyOutcome({ status: 0, problem: null, retryAfterSeconds: null });
    const away = applyOutcome({ status: 502, problem: problem("upstream-unavailable", 502), retryAfterSeconds: null });

    expect(closed.kind === "refused" && closed.alert.title).toBe("This job is no longer open");
    expect(offline.kind === "refused" && offline.alert.title).toBe("Connection lost");
    expect(away.kind === "refused" && away.alert.title).toBe("Applications cannot be sent right now");
  });

  it("explains any other refusal from its problem document", () => {
    const outcome = applyOutcome({ status: 500, problem: { type: "about:blank", title: "Server error", status: 500, detail: "It broke." }, retryAfterSeconds: null });

    expect(outcome).toEqual({ kind: "refused", alert: { title: "Server error", detail: "It broke. What you typed is kept." } });
  });
});

describe("waitText", () => {
  it("rounds a wait up to seconds, minutes or hours", () => {
    expect(waitText(1)).toBe("1 second");
    expect(waitText(45)).toBe("45 seconds");
    expect(waitText(90)).toBe("2 minutes");
    expect(waitText(600)).toBe("10 minutes");
    expect(waitText(86_400)).toBe("24 hours");
  });
});
