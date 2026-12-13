import type { ApplyForJobBody } from "@/lib/api/types";
import { sortFieldProblems } from "@/lib/forms/problem-fields";
import type { Problem } from "@/lib/problem";
import { describeProblem, problemSlug } from "@/lib/problem-messages";

/*
 * The careers application form: what it holds, the checks the browser makes
 * before sending (hints only: the API checks everything again, the file's
 * real type included), the multipart body it sends, and what each answer
 * means for the person applying. The limits are the API's own.
 */

export const NAME_MAX = 100;
export const EMAIL_MAX = 254;
export const LOCATION_MAX = 80;
export const COVER_NOTE_MAX = 2_000;
/** 5 MiB, the API's limit for a resume. */
export const RESUME_MAX_BYTES = 5 * 1024 * 1024;
/** What the file picker offers: PDF and Word documents. */
export const RESUME_ACCEPT = ".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document";

/** The fields a person fills in (the honeypot is not one of them). */
export type ApplyField = "first_name" | "last_name" | "email" | "location" | "cover_note" | "resume" | "consent";

export interface ApplyValues {
  first_name: string;
  last_name: string;
  email: string;
  location: string;
  cover_note: string;
  resume: File | null;
  consent: boolean;
  /** The honeypot. Nobody sees it, so it stays empty unless a bot fills it in. */
  website: string;
}

export type ApplyProblems = Partial<Record<ApplyField, string>>;

/** The order the fields appear in, so the first one with a problem can take focus. */
export const APPLY_FIELDS: readonly ApplyField[] = ["first_name", "last_name", "email", "location", "resume", "cover_note", "consent"];

export function emptyApplyValues(): ApplyValues {
  return { first_name: "", last_name: "", email: "", location: "", cover_note: "", resume: null, consent: false, website: "" };
}

/** A plausible address: something, an @, and a domain with a dot. The API decides what it accepts. */
const EMAIL_SHAPE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const RESUME_EXTENSION = /\.(pdf|docx)$/i;

function nameProblem(value: string, which: "first" | "last"): string | undefined {
  const length = value.trim().length;
  if (length === 0) {
    return `Enter your ${which} name.`;
  }
  return length > NAME_MAX ? `Keep your ${which} name to ${NAME_MAX} characters or fewer.` : undefined;
}

function emailProblem(value: string): string | undefined {
  const email = value.trim();
  if (email === "") {
    return "Enter an email address.";
  }
  if (email.length > EMAIL_MAX || !EMAIL_SHAPE.test(email)) {
    return "Enter an email address such as name@example.com.";
  }
  return undefined;
}

function resumeProblem(file: File | null): string | undefined {
  if (file === null) {
    return "Choose your resume, a PDF or a Word document.";
  }
  if (!RESUME_EXTENSION.test(file.name)) {
    return "Choose a PDF, or a Word document saved as .docx.";
  }
  if (file.size === 0) {
    return "That file is empty. Choose your resume again.";
  }
  return file.size > RESUME_MAX_BYTES ? "That file is larger than 5 MB. Choose a smaller one." : undefined;
}

/** What is wrong with the form before it is sent, field by field; empty when it can go. */
export function applyProblems(values: ApplyValues): ApplyProblems {
  const problems: ApplyProblems = {
    first_name: nameProblem(values.first_name, "first"),
    last_name: nameProblem(values.last_name, "last"),
    email: emailProblem(values.email),
    location: values.location.trim().length > LOCATION_MAX ? `Keep this to ${LOCATION_MAX} characters or fewer.` : undefined,
    resume: resumeProblem(values.resume),
    cover_note: values.cover_note.trim().length > COVER_NOTE_MAX ? `Keep this to ${COVER_NOTE_MAX.toLocaleString("en-IN")} characters or fewer.` : undefined,
    consent: values.consent ? undefined : "Tick the box to agree, so the application can be kept.",
  };
  return Object.fromEntries(Object.entries(problems).filter(([, message]) => message !== undefined));
}

/** The first field, in form order, that has a problem. */
export function firstProblemField(problems: ApplyProblems): ApplyField | null {
  return APPLY_FIELDS.find((field) => problems[field] !== undefined) ?? null;
}

/** The form's text fields, named as the API's multipart body names them. */
export type ApplyTextFields = Required<Omit<ApplyForJobBody, "resume">>;

/**
 * The multipart body the API takes: every text field by its own name (an
 * optional one left empty goes as empty text, which the API reads as not
 * given), then the resume as a file under its own name. The honeypot always
 * goes, as it would from any browser.
 */
export function applyBody(jobId: string, values: ApplyValues): FormData {
  const fields: ApplyTextFields = {
    job_id: jobId,
    first_name: values.first_name.trim(),
    last_name: values.last_name.trim(),
    email: values.email.trim(),
    location: values.location.trim(),
    cover_note: values.cover_note.trim(),
    consent: values.consent ? "true" : "false",
    website: values.website,
  };
  const body = new FormData();
  for (const [name, value] of Object.entries(fields)) {
    body.set(name, value);
  }
  if (values.resume !== null) {
    body.set("resume", values.resume, values.resume.name);
  }
  return body;
}

/** The API's answer to an application, as far as the form needs it. */
export interface ApplyAnswer {
  status: number;
  /** The problem document of a refusal, when there is one. */
  problem: Problem | null;
  /** From Retry-After on a 429, when the server said how long to wait. */
  retryAfterSeconds: number | null;
}

export interface ApplyAlert {
  title: string;
  detail: string;
}

export type ApplyOutcome =
  /** The application went in (the API answers a bot's or a repeat exactly the same way). */
  | { kind: "received" }
  /** Something the person can fix in the form: messages for its fields, and an alert for the rest. */
  | { kind: "invalid"; problems: ApplyProblems; alert: ApplyAlert | null }
  /** Nothing to fix in the form: why it did not go, and what to do. */
  | { kind: "refused"; alert: ApplyAlert };

const KEPT = "What you typed is kept.";

const FILE_FIELD_MESSAGES: Record<string, string> = {
  "file-too-large": "That file is larger than 5 MB. Choose a smaller one.",
  "payload-too-large": "That file is larger than 5 MB. Choose a smaller one.",
  "unsupported-file-type": "Choose a PDF, or a Word document saved as .docx without a password.",
  "empty-file": "That file is empty. Choose your resume again.",
};

const API_FIELDS: ReadonlySet<string> = new Set<ApplyField>(["first_name", "last_name", "email", "location", "cover_note", "resume", "consent"]);

/** "45 seconds", "4 minutes", "3 hours": a wait in words, rounded up. */
export function waitText(seconds: number): string {
  if (seconds < 90) {
    return `${seconds} second${seconds === 1 ? "" : "s"}`;
  }
  const minutes = Math.ceil(seconds / 60);
  if (minutes < 90) {
    return `${minutes} minutes`;
  }
  return `${Math.ceil(minutes / 60)} hours`;
}

function tooManyAlert(retryAfterSeconds: number | null): ApplyAlert {
  const when = retryAfterSeconds === null || retryAfterSeconds <= 0 ? "in a few minutes" : `in ${waitText(retryAfterSeconds)}`;
  return {
    title: "Please wait a little",
    detail: `This form takes only a few applications at a time, and it has had its share for now. Try again ${when}. ${KEPT}`,
  };
}

function invalidFields(problem: Problem): ApplyOutcome {
  const { byField, other } = sortFieldProblems<ApplyField>(problem, (apiField) => (API_FIELDS.has(apiField) ? (apiField as ApplyField) : null));
  const problems: ApplyProblems = Object.fromEntries(byField.map(({ field, message }) => [field, message]));
  const alert = other.length > 0 || byField.length === 0 ? { title: "Some details need another look", detail: other.join(" ") || describeProblem(problem).detail } : null;
  return { kind: "invalid", problems, alert };
}

/** What an answer from the API means for the person applying. */
export function applyOutcome({ status, problem, retryAfterSeconds }: ApplyAnswer): ApplyOutcome {
  if (status >= 200 && status < 300) {
    return { kind: "received" };
  }
  const slug = problem === null ? null : problemSlug(problem.type);
  if (slug === "sandbox-email") {
    return { kind: "invalid", problems: { email: "This demo takes made-up addresses only. Use one at example.com, such as name@example.com." }, alert: null };
  }
  if (slug !== null && slug in FILE_FIELD_MESSAGES) {
    return { kind: "invalid", problems: { resume: FILE_FIELD_MESSAGES[slug] }, alert: null };
  }
  if (status === 413) {
    return { kind: "invalid", problems: { resume: "That file is larger than 5 MB. Choose a smaller one." }, alert: null };
  }
  if (status === 422 && problem !== null) {
    return invalidFields(problem);
  }
  if (status === 429) {
    return { kind: "refused", alert: tooManyAlert(retryAfterSeconds) };
  }
  if (status === 404) {
    return { kind: "refused", alert: { title: "This job is no longer open", detail: "It closed while you were applying. The other open jobs are on the careers page." } };
  }
  if (status === 0) {
    return { kind: "refused", alert: { title: "Connection lost", detail: `Your browser could not reach Verve. Check your connection and try again. ${KEPT}` } };
  }
  if (status >= 502 && status <= 504) {
    return { kind: "refused", alert: { title: "Applications cannot be sent right now", detail: `Verve could not reach its API. Try again in a moment. ${KEPT}` } };
  }
  const described = problem === null ? null : describeProblem(problem);
  return {
    kind: "refused",
    alert: { title: described?.title ?? "The application did not go through", detail: `${described?.detail ?? "Try again in a moment."} ${KEPT}` },
  };
}
