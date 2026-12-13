import { createElement, Suspense, type ComponentType, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { ViewerProvider } from "@/components/session/viewer-provider";
import type { Absence, Application, Interview, Offer, OfferTemplate, Permission, Requisition, Scorecard, ScorecardSummary } from "@/lib/api/types";
import type { GradeOption } from "@/lib/performance/grades";
import { toPersonView } from "@/lib/performance/mappers";
import type { PersonView } from "@/lib/performance/types";
import type { InterviewView, PanelSeatView } from "@/lib/recruiting/interviews";
import type { OfferDefaults, OfferForm, OfferTemplateView } from "@/lib/recruiting/offers";
import type { AggregateView, Competency, Recommendation, Score, ScorecardSummaryView, ScorecardView } from "@/lib/recruiting/scorecards";
import type { Viewer } from "@/lib/session/viewer";

import { person } from "./approvals";

/*
 * Fixtures for the interview, scorecard and offer tests, shaped like the
 * views the pages build from the API's answers. Everyone in them is
 * synthetic, like everyone in the demo.
 */

/** The instant the offices' clocks show `time` on `date`: India is 5 h 30 min ahead of UTC all year. */
export function ist(date: string, time: string): string {
  return new Date(`${date}T${time}:00+05:30`).toISOString();
}

/** The API's clock in the tests: Thursday 10 December 2026, 10:00 in the offices. */
export const TODAY = "2026-12-10";
export const NOW = Date.parse(ist(TODAY, "10:00"));

/* ---------------------------------------------------------------- interviews */

/** Someone as the pages show people, with the same id as `person(name)`. */
export function panelist(name: string, overrides: Partial<PersonView> = {}): PersonView {
  return { ...toPersonView(person(name)), ...overrides };
}

export function seat(name: string, submittedAt: string | null = null): PanelSeatView {
  return { person: panelist(name), submittedAt };
}

/** A technical interview by video on Monday 14 December, 10:30–11:30 IST, with two people on the panel. */
export function interview(id: string, overrides: Partial<InterviewView> = {}): InterviewView {
  return {
    id,
    applicationId: "app-devika",
    requisitionId: "req-backend",
    candidateId: "cand-devika",
    candidateName: "Devika Rao",
    jobTitle: "Backend Engineer",
    kind: "technical",
    startsAt: ist("2026-12-14", "10:30"),
    endsAt: ist("2026-12-14", "11:30"),
    mode: "video",
    locationId: null,
    location: null,
    meetingLink: `https://meet.example.com/${id}`,
    status: "scheduled",
    cancelReason: null,
    panel: [seat("Priya Nair"), seat("Arjun Mehta")],
    mySeat: null,
    scheduledBy: "Meera Iyer",
    version: 1,
    ...overrides,
  };
}

/** Time away as the public availability shows it: approved, and whole days unless overridden. */
export function absence(name: string, startsOn: string, endsOn: string = startsOn, overrides: Partial<Absence> = {}): Absence {
  return {
    employee: person(name),
    starts_on: startsOn,
    ends_on: endsOn,
    half_day_start: false,
    half_day_end: false,
    status: "approved",
    ...overrides,
  };
}

/* ---------------------------------------------------------------- scorecards */

export function ratings(overrides: Partial<Record<Competency, Score>> = {}): Record<Competency, Score> {
  return { role_skills: 3, problem_solving: 3, communication: 3, collaboration: 3, ownership: 3, ...overrides };
}

export function recommendations(counts: Partial<Record<Recommendation, number>> = {}): Record<Recommendation, number> {
  return { strong_no: 0, no: 0, yes: 0, strong_yes: 0, ...counts };
}

export function scorecard(id: string, interviewer: string, overrides: Partial<ScorecardView> = {}): ScorecardView {
  return {
    id,
    interviewer: panelist(interviewer),
    interviewKind: "technical",
    ratings: ratings(),
    recommendation: "yes",
    notes: "Talked through the cache's trade-offs clearly and asked good questions about the data.",
    submittedAt: ist("2026-12-14", "12:10"),
    ...overrides,
  };
}

export function aggregate(overrides: Partial<AggregateView> = {}): AggregateView {
  return {
    count: 2,
    means: { role_skills: 3.5, problem_solving: 3, communication: 3.5, collaboration: 3, ownership: 2.5 },
    recommendations: recommendations({ strong_yes: 1, yes: 1 }),
    ...overrides,
  };
}

/** What the panel made of an application, for a viewer who may see all of it. */
export function scorecardSummary(overrides: Partial<ScorecardSummaryView> = {}): ScorecardSummaryView {
  return {
    scorecards: [
      scorecard("sc-priya", "Priya Nair", { recommendation: "strong_yes", ratings: ratings({ role_skills: 4, communication: 4, ownership: 2 }) }),
      scorecard("sc-arjun", "Arjun Mehta"),
    ],
    aggregate: aggregate(),
    hiddenUntilSubmitted: false,
    awaiting: [],
    ...overrides,
  };
}

/* ---------------------------------------------------------------- offers */

export const TEMPLATES: OfferTemplateView[] = [
  { id: "tpl-standard", name: "Standard offer", employmentType: null },
  { id: "tpl-intern", name: "Internship offer", employmentType: "intern" },
];

export const DEPARTMENTS = [
  { id: "dept-eng", name: "Engineering" },
  { id: "dept-sales", name: "Sales" },
];

export const OFFICES = [
  { id: "loc-blr", name: "Bengaluru" },
  { id: "loc-pune", name: "Pune" },
];

/** The ladder, deliberately out of order: the composer sorts it by rank. */
export const LADDER: GradeOption[] = [
  { code: "L3", name: "Senior", rank: 3 },
  { code: "L1", name: "Associate", rank: 1 },
  { code: "L2", name: "Professional", rank: 2 },
  { code: "L4", name: "Lead", rank: 4 },
  { code: "L5", name: "Principal", rank: 5 },
];

/** What a full-time backend job in Bengaluru suggests for its offer. */
export function offerDefaults(overrides: Partial<OfferDefaults> = {}): OfferDefaults {
  return {
    title: "Backend Engineer",
    departmentId: "dept-eng",
    locationId: "loc-blr",
    employmentType: "full_time",
    gradeFrom: "L2",
    gradeTo: "L3",
    hiringManager: panelist("Meera Iyer"),
    ...overrides,
  };
}

/** A complete offer that can be saved on `TODAY`. */
export function offerForm(overrides: Partial<OfferForm> = {}): OfferForm {
  return {
    templateId: "tpl-standard",
    title: "Backend Engineer",
    grade: "L3",
    departmentId: "dept-eng",
    locationId: "loc-blr",
    manager: panelist("Meera Iyer"),
    employmentType: "full_time",
    startDate: "2027-01-11",
    expiresOn: "2026-12-17",
    annualCtc: "18,50,000",
    ...overrides,
  };
}

/** A value as the API merges it into a letter: a backslash before ASCII punctuation, and newlines as spaces. */
export function escapeMarkdown(value: string): string {
  return value.replace(/\r?\n/g, " ").replace(/[!-/:-@[-`{-~]/g, "\\$&");
}

/** An offer letter as the API writes it from a template, with `candidateName` merged in. */
export function offerLetter(candidateName: string): string {
  return [
    "### Offer of employment",
    "",
    `Dear ${escapeMarkdown(candidateName)},`,
    "",
    `We are glad to offer you the role of **${escapeMarkdown("Backend Engineer")}** in ${escapeMarkdown("Engineering")}, starting on ${escapeMarkdown("11 January 2027")}.`,
    "",
    `- Annual CTC: ${escapeMarkdown("₹18,50,000")}`,
    `- Office: ${escapeMarkdown("Bengaluru")}`,
    "",
    `Please let us know by ${escapeMarkdown("17 December 2026")}.`,
  ].join("\n");
}

/* ---------------------------------------------------------------- the API's answers */

/** An interview as the API sends it: the same one as `interview(id)`, before mapping. */
export function interviewSource(id: string, overrides: Partial<Interview> = {}): Interview {
  return {
    id,
    application_id: "app-devika",
    requisition_id: "req-backend",
    candidate_id: "cand-devika",
    candidate_name: "Devika Rao",
    job_title: "Backend Engineer",
    kind: "technical",
    starts_at: ist("2026-12-14", "10:30"),
    ends_at: ist("2026-12-14", "11:30"),
    mode: "video",
    location: null,
    meeting_link: `https://meet.example.com/${id}`,
    status: "scheduled",
    cancel_reason: null,
    panel: [
      { employee_id: panelist("Priya Nair").id, name: "Priya Nair", title: "Software Engineer", submitted_at: null },
      { employee_id: panelist("Arjun Mehta").id, name: "Arjun Mehta", title: "Software Engineer", submitted_at: null },
    ],
    my_seat: null,
    scheduled_by: { id: "user-meera", name: "Meera Iyer" },
    created_at: "2026-12-09T05:00:00Z",
    version: 1,
    ...overrides,
  };
}

export function scorecardSource(id: string, interviewer: string, overrides: Partial<Scorecard> = {}): Scorecard {
  return {
    id,
    interview_id: "int-1",
    interview_kind: "technical",
    interviewer_id: panelist(interviewer).id,
    interviewer_name: interviewer,
    ratings: ratings(),
    recommendation: "yes",
    notes: "Talked through the cache's trade-offs clearly and asked good questions about the data.",
    submitted_at: ist("2026-12-14", "12:10"),
    ...overrides,
  };
}

/** The API's summary of `scorecardSummary()`: means as decimal text, counts by name. */
export function scorecardSummarySource(overrides: Partial<ScorecardSummary> = {}): ScorecardSummary {
  return {
    scorecards: [
      scorecardSource("sc-priya", "Priya Nair", { recommendation: "strong_yes", ratings: ratings({ role_skills: 4, communication: 4, ownership: 2 }) }),
      scorecardSource("sc-arjun", "Arjun Mehta"),
    ],
    aggregate: {
      count: 2,
      means: { role_skills: "3.5", problem_solving: "3.0", communication: "3.5", collaboration: "3.0", ownership: "2.5" },
      recommendations: { strong_yes: 1, yes: 1 },
    },
    hidden_until_submitted: false,
    awaiting: [],
    ...overrides,
  };
}

/** An application at Offer, as the API sends it. */
export function applicationSource(overrides: Partial<Application> = {}): Application {
  return {
    id: "app-devika",
    requisition_id: "req-backend",
    job_title: "Backend Engineer",
    candidate: { id: "cand-devika", first_name: "Devika", last_name: "Rao", email: "devika.rao@mail.example.com", location: "Pune", version: 1 },
    stage: "offer",
    stage_entered_at: "2026-12-09T05:00:00Z",
    source: "careers",
    cover_note: "I have built payment APIs for four years.",
    applied_at: "2026-11-20T05:00:00Z",
    allowed_moves: [],
    closed_from_stage: null,
    closed_note: null,
    created_by: null,
    employee_id: null,
    hired_at: null,
    referred_by: null,
    referrer_name: null,
    rejection_reason: null,
    withdrawal_reason: null,
    other_applications: [],
    version: 3,
    ...overrides,
  };
}

/** The open backend job the offers are for: grades L2 to L3, Meera's hire. */
export function requisitionSource(overrides: Partial<Requisition> = {}): Requisition {
  return {
    id: "req-backend",
    title: "Backend Engineer",
    department: { id: "dept-eng", name: "Engineering", hue: 4 },
    location: { id: "loc-blr", name: "Bengaluru", city: "Bengaluru" },
    employment_type: "full_time",
    grade_from: "L2",
    grade_to: "L3",
    hiring_manager: { id: panelist("Meera Iyer").id, code: "VRV-0007", name: "Meera Iyer" },
    openings: 2,
    hired_count: 0,
    status: "open",
    description_md: "Build the services behind payroll.",
    allowed_actions: [],
    stage_counts: { applied: 4, screening: 2, interview: 2, offer: 1, hired: 0, rejected: 1, withdrawn: 0 },
    closed_at: null,
    closed_reason: null,
    created_at: "2026-11-01T05:00:00Z",
    created_by: { id: "user-meera", name: "Meera Iyer" },
    opened_at: "2026-11-02T05:00:00Z",
    submitted_at: "2026-11-01T06:00:00Z",
    version: 2,
    ...overrides,
  };
}

export const TEMPLATE_SOURCES: OfferTemplate[] = [
  { id: "tpl-standard", name: "Standard offer", employment_type: null, active: true, body_md: "Dear {{candidate_first_name}}," },
  { id: "tpl-intern", name: "Internship offer", employment_type: "intern", active: true, body_md: "Dear {{candidate_first_name}}," },
  { id: "tpl-old", name: "Old offer", employment_type: null, active: false, body_md: "Dear {{candidate_name}}," },
];

/** A draft offer to Devika as the API sends it, letter included. */
export function offerSource(id: string, overrides: Partial<Offer> = {}): Offer {
  return {
    id,
    application_id: "app-devika",
    requisition_id: "req-backend",
    candidate_name: "Devika Rao",
    status: "draft",
    template_id: "tpl-standard",
    title: "Backend Engineer",
    grade: "L3",
    department: { id: "dept-eng", name: "Engineering", hue: 4 },
    location: { id: "loc-blr", name: "Bengaluru", city: "Bengaluru" },
    manager: { id: panelist("Meera Iyer").id, code: "VRV-0007", name: "Meera Iyer" },
    employment_type: "full_time",
    start_date: "2027-01-11",
    expires_on: "2026-12-17",
    annual_ctc: "1850000.00",
    currency: "INR",
    letter_md: offerLetter("Devika Rao"),
    expired: false,
    sent_at: null,
    sent_by: null,
    decided_at: null,
    decided_by: null,
    decline_reason: null,
    decline_note: null,
    withdraw_reason: null,
    created_at: "2026-12-10T04:00:00Z",
    created_by: { id: "user-meera", name: "Meera Iyer" },
    version: 1,
    ...overrides,
  };
}

/* ---------------------------------------------------------------- rendering the parts that talk to the API */

/** What openapi-fetch resolves to: the data on success, the problem document on failure (no ETag, so no version). */
export function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status, headers: new Headers() } });
}

/** A problem document as the API sends it. */
export function problem(slug: string, status: number, detail = "The API refused this in a test.") {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status, detail }, status);
}

/** Someone signed in with `permissions`; their person record is `person(name)`'s, unless left out. */
export function viewerWith(permissions: Permission[], name: string | null = "Priya Nair"): Viewer {
  const record = name === null ? null : panelist(name);
  return {
    userId: `user-${record?.id ?? "admin"}`,
    email: "someone@example.com",
    role: permissions.includes("compensation.write") ? "hr" : permissions.includes("recruiting.write") ? "manager" : "employee",
    permissions,
    employee: record && { id: record.id, code: "VRV-0001", name: record.name, title: record.title ?? "", tileColor: record.tileColor },
  };
}

/** HR, who hire, schedule and make offers. */
export const HR_PERMISSIONS: Permission[] = ["directory.read", "recruiting.read", "recruiting.write", "recruiting.manage", "compensation.write"];

/** A query cache for one test, with the API's clock already read: `TODAY`, and no offset from the device's (faked) clock. */
export function clientWithClock(): QueryClient {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  client.setQueryData(["clock"], { today: TODAY, timeZone: "Asia/Kolkata", offsetMs: 0 });
  return client;
}

/** `children` as a page has them: the viewer, the query cache and a boundary to wait in. */
export function pageWrapper(client: QueryClient, viewer: Viewer) {
  const Viewing = ViewerProvider as ComponentType<{ viewer: Promise<Viewer | null>; children?: ReactNode }>;
  return function Wrapper({ children }: { children: ReactNode }) {
    return createElement(Viewing, { viewer: Promise.resolve(viewer) }, createElement(QueryClientProvider, { client }, createElement(Suspense, null, children)));
  };
}
