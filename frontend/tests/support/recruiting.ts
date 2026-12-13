import { createElement, type ComponentType } from "react";

import type { AllowedMove, Application, ApplicationCard, Pipeline, Requisition, RequisitionCard, StageCounts } from "@/lib/api/types";
import type { CompanyDay } from "@/lib/recruiting/pipeline";
import { BOARD_STAGES } from "@/lib/recruiting/stages";
import type { Stage } from "@/lib/recruiting/types";

import { motionMock as dragMotionMock } from "./talent";

/*
 * Fixtures for the recruiting tests, typed as the API's answers. Every
 * candidate in them is fictional, with an address at mail.example.com; the
 * staff are the demo company's synthetic people.
 */

/** The demo's frozen day, in the company's time zone. */
export const TODAY: CompanyDay = { today: "2026-12-10", timeZone: "Asia/Kolkata" };

function slugOf(name: string): string {
  return name.toLowerCase().replace(/\s+/g, "-");
}

function initialsOf(name: string): string {
  return name
    .split(" ")
    .map((part) => part[0] ?? "")
    .join("")
    .slice(0, 2)
    .toUpperCase();
}

/** A manager as the API refers to them on a job. */
export function staff(name: string, code = "VRV-0004"): RequisitionCard["hiring_manager"] {
  return { id: `emp-${slugOf(name)}`, name, code };
}

const move = (stage: Stage): AllowedMove => ({ stage, needs_reason: false, via: "move" });
const close = (stage: "rejected" | "withdrawn"): AllowedMove => ({ stage, needs_reason: true, via: "move" });
const CLOSE_BOTH = [close("rejected"), close("withdrawn")];

/**
 * The moves the transition table allows from `stage` for HR (who may make
 * every move) or for the job's hiring manager (who may not move anyone into
 * or out of Offer), as the API lists them on a card. A closed application
 * goes back only to `closedFrom`; an accepted offer adds the hire.
 */
export function movesFor(stage: Stage, who: "hr" | "manager" = "hr", options: { closedFrom?: Stage; offerAccepted?: boolean } = {}): AllowedMove[] {
  const hr = who === "hr";
  switch (stage) {
    case "applied":
      return [move("screening"), ...CLOSE_BOTH];
    case "screening":
      return [move("applied"), move("interview"), ...CLOSE_BOTH];
    case "interview":
      return [move("screening"), ...(hr ? [move("offer")] : []), ...CLOSE_BOTH];
    case "offer":
      if (!hr) {
        return [];
      }
      return options.offerAccepted ? [{ stage: "hired", needs_reason: false, via: "hire" }] : [move("interview"), ...CLOSE_BOTH];
    case "hired":
      return [];
    case "rejected":
    case "withdrawn": {
      const back = options.closedFrom ?? "applied";
      return back === "offer" && !hr ? [] : [move(back)];
    }
  }
}

/** A candidate's application as a card on the board. */
export function cardSource(name: string, stage: Stage, overrides: Partial<ApplicationCard> = {}): ApplicationCard {
  return {
    id: `app-${slugOf(name)}`,
    candidate_id: `cand-${slugOf(name)}`,
    candidate_name: name,
    initials: initialsOf(name),
    stage,
    stage_entered_at: "2026-12-06T05:30:00Z",
    closed_from_stage: null,
    source: "careers",
    resume_status: "parsed",
    next_interview_at: null,
    scorecards: 0,
    offer_status: null,
    allowed_moves: movesFor(stage),
    version: 1,
    ...overrides,
  };
}

const COUNTS: StageCounts = { applied: 4, screening: 2, interview: 1, offer: 1, hired: 0, rejected: 1, withdrawn: 0 };

/** A job as the jobs list shows it: Senior Backend Engineer in Bengaluru, open since 20 November. */
export function jobSource(id: string, overrides: Partial<RequisitionCard> = {}): RequisitionCard {
  return {
    id,
    title: "Senior Backend Engineer",
    department: { id: "dept-engineering", name: "Engineering", hue: 210 },
    location: { id: "loc-bengaluru", name: "Bengaluru office", city: "Bengaluru" },
    employment_type: "full_time",
    status: "open",
    hiring_manager: staff("Arjun Mehta"),
    openings: 2,
    hired_count: 0,
    opened_at: "2026-11-20T04:30:00Z",
    stage_counts: COUNTS,
    allowed_actions: ["update", "hold", "close", "add_application"],
    version: 4,
    ...overrides,
  };
}

/** A job's board as the API sends it: its open and hired applications by column, then the closed ones. */
export function pipelineSource(cards: readonly ApplicationCard[], requisition: RequisitionCard = jobSource("req-backend")): Pipeline {
  return {
    requisition,
    columns: BOARD_STAGES.map((stage) => ({ stage, applications: cards.filter((card) => card.stage === stage) })),
    closed: cards.filter((card) => card.stage === "rejected" || card.stage === "withdrawn"),
  };
}

/** One application in full, as the candidate drawer reads it. */
export function applicationSource(overrides: Partial<Application> = {}): Application {
  return {
    id: "app-ira-kulkarni",
    requisition_id: "req-backend",
    job_title: "Senior Backend Engineer",
    candidate: { id: "cand-ira-kulkarni", first_name: "Ira", last_name: "Kulkarni", email: "ira.kulkarni@mail.example.com", location: "Pune", version: 1 },
    stage: "screening",
    stage_entered_at: "2026-12-06T05:30:00Z",
    closed_from_stage: null,
    applied_at: "2026-12-01T06:00:00Z",
    source: "referral",
    referred_by: "emp-priya-nair",
    referrer_name: "Priya Nair",
    cover_note: "I have run payment services for four years and would like to build HR systems next.",
    rejection_reason: null,
    withdrawal_reason: null,
    closed_note: null,
    created_by: null,
    employee_id: null,
    hired_at: null,
    allowed_moves: movesFor("screening"),
    other_applications: [],
    version: 3,
    ...overrides,
  };
}

/** One job in full, as its drawer edits it. */
export function requisitionSource(overrides: Partial<Requisition> = {}): Requisition {
  return {
    ...jobSource("req-backend"),
    grade_from: "L4",
    grade_to: "L5",
    description_md: "Build and run the services behind payroll and hiring.",
    closed_at: null,
    closed_reason: null,
    created_at: "2026-11-18T05:00:00Z",
    created_by: { id: "user-meera-iyer", name: "Meera Iyer" },
    submitted_at: "2026-11-19T05:00:00Z",
    ...overrides,
  };
}

/**
 * Stands in for a panel another part of the app owns, so a test sees which
 * props it was mounted with (as JSON in an element with `testId`) and does
 * not depend on what the panel fetches.
 */
export function propsProbe(testId: string): ComponentType<Record<string, unknown>> {
  return function Probe(props: Record<string, unknown>) {
    return createElement("p", { "data-testid": testId }, JSON.stringify(props));
  };
}

/*
 * Motion without the animation, for the board: the drag-aware mock of the
 * talent tests, which also drops `layoutScroll` (the board's scrolling row
 * sets it so cards animate from the right place when the row is scrolled).
 *
 *   vi.mock("motion/react", async () => (await import("../../support/recruiting")).motionMock);
 */

const scrollFree = new Map<string, ComponentType<Record<string, unknown>>>();

function withoutLayoutScroll(tag: string): ComponentType<Record<string, unknown>> {
  let component = scrollFree.get(tag);
  if (!component) {
    const Inner = dragMotionMock.m[tag] as ComponentType<Record<string, unknown>>;
    component = function ScrollFree(props: Record<string, unknown>) {
      return createElement(Inner, Object.fromEntries(Object.entries(props).filter(([name]) => name !== "layoutScroll")));
    };
    scrollFree.set(tag, component);
  }
  return component;
}

const m = new Proxy({}, { get: (_target, tag: string) => withoutLayoutScroll(tag) }) as Record<string, ComponentType<Record<string, unknown>>>;

export const motionMock = { ...dragMotionMock, m, motion: m };
