import type {
  AllowedMove,
  ApplicationSource,
  BoardStage,
  CloseReason,
  ClosedStage,
  OfferStatus,
  OpenStage,
  ParseStatus,
  RejectionReason,
  RequisitionStatus,
  Stage,
  WithdrawalReason,
} from "./types";

/*
 * An application's stages and the words for them. Whether a move is allowed
 * is the API's call (every card lists its legal targets), but when a drop is
 * refused the board says why, in the same words the API uses for the same
 * cell of its transition table.
 */

export type Tone = "neutral" | "brand" | "success" | "warning" | "danger";

/** The stages a candidate moves through, in order. */
export const OPEN_STAGES: readonly OpenStage[] = ["applied", "screening", "interview", "offer"];
/** The board's columns, left to right. */
export const BOARD_STAGES: readonly BoardStage[] = [...OPEN_STAGES, "hired"];
/** The closed stages, shown when the board's "Closed" switch is on. */
export const CLOSED_STAGES: readonly ClosedStage[] = ["rejected", "withdrawn"];

export const STAGE: Record<Stage, { label: string; tone: Tone }> = {
  applied: { label: "Applied", tone: "neutral" },
  screening: { label: "Screening", tone: "neutral" },
  interview: { label: "Interview", tone: "neutral" },
  offer: { label: "Offer", tone: "brand" },
  hired: { label: "Hired", tone: "success" },
  rejected: { label: "Rejected", tone: "danger" },
  withdrawn: { label: "Withdrawn", tone: "neutral" },
};

export function stageLabel(stage: Stage): string {
  return STAGE[stage].label;
}

export function isClosedStage(stage: Stage): stage is ClosedStage {
  return stage === "rejected" || stage === "withdrawn";
}

/** 0 for Applied up to 4 for Hired; the closed stages have no place in the order. */
function stepOf(stage: Stage): number | null {
  const index = BOARD_STAGES.indexOf(stage as BoardStage);
  return index === -1 ? null : index;
}

export const REJECTION_REASONS: readonly { value: RejectionReason; label: string }[] = [
  { value: "skills_mismatch", label: "Skills do not match the role" },
  { value: "experience_mismatch", label: "Experience does not match the role" },
  { value: "interview_feedback", label: "Interview feedback" },
  { value: "position_filled", label: "The position is filled" },
  { value: "compensation_mismatch", label: "Pay expectations do not match" },
  { value: "location_mismatch", label: "The location does not work" },
  { value: "no_show", label: "Did not attend" },
  { value: "duplicate", label: "Duplicate application" },
  { value: "other", label: "Other (add a note)" },
];

export const WITHDRAWAL_REASONS: readonly { value: WithdrawalReason; label: string }[] = [
  { value: "accepted_other_offer", label: "Accepted another offer" },
  { value: "compensation", label: "Pay" },
  { value: "location", label: "Location" },
  { value: "role_fit", label: "The role is not a fit" },
  { value: "personal", label: "Personal reasons" },
  { value: "no_response", label: "Stopped responding" },
  { value: "other", label: "Other (add a note)" },
];

/** The reasons a stage accepts: each closed stage has its own list. */
export function reasonsFor(stage: ClosedStage): readonly { value: CloseReason; label: string }[] {
  return stage === "rejected" ? REJECTION_REASONS : WITHDRAWAL_REASONS;
}

/** "Pay expectations do not match" for compensation_mismatch, read from the stage's own list. */
export function reasonLabel(stage: ClosedStage, reason: CloseReason): string {
  return reasonsFor(stage).find((item) => item.value === reason)?.label ?? reason;
}

/** The longest note a move takes (the API's limit). */
export const NOTE_MAX = 500;

export interface ReasonProblems {
  reason?: string;
  note?: string;
}

/** What is wrong with a closing reason before it is sent; empty when it can go. Other needs a note. */
export function reasonProblems(stage: ClosedStage, reason: CloseReason | null, note: string): ReasonProblems {
  const problems: ReasonProblems = {};
  if (reason === null || !reasonsFor(stage).some((item) => item.value === reason)) {
    problems.reason = stage === "rejected" ? "Choose why the candidate is rejected." : "Choose why the candidate withdrew.";
  }
  const length = note.trim().length;
  if (reason === "other" && length === 0) {
    problems.note = "Other needs a note: say what happened.";
  } else if (length > NOTE_MAX) {
    problems.note = `Keep the note to ${NOTE_MAX} characters or fewer.`;
  }
  return problems;
}

/** The move the viewer may make to `stage`, or null when it is not one of the card's legal targets. */
export function allowedMove(card: { allowedMoves: readonly AllowedMove[] }, stage: Stage): AllowedMove | null {
  return card.allowedMoves.find((move) => move.stage === stage) ?? null;
}

/** The stages the card may go to, in the board's order, closed stages last. */
export function legalStages(card: { allowedMoves: readonly AllowedMove[] }): Stage[] {
  const order: readonly Stage[] = [...BOARD_STAGES, ...CLOSED_STAGES];
  return order.filter((stage) => allowedMove(card, stage) !== null);
}

/** A card the board explains refusals for. */
export interface RefusalSubject {
  stage: Stage;
  allowedMoves: readonly AllowedMove[];
  /** For a rejected or withdrawn application, the stage it was closed from, when the API says. */
  closedFrom?: Stage | null;
}

export interface RefusalContext {
  jobStatus: RequisitionStatus;
  /** Whether the viewer is HR (holds compensation.write): only HR moves candidates into and out of Offer, and hires. */
  hr: boolean;
}

/**
 * Why `card` cannot go to `to`, in the words the API uses for the same cell
 * of its transition table, or null when it can (or is there already).
 */
export function refusalReason(card: RefusalSubject, to: Stage, context: RefusalContext): string | null {
  const from = card.stage;
  if (from === to || allowedMove(card, to) !== null) {
    return null;
  }
  if (from === "hired") {
    return "Hired is final.";
  }
  if (context.jobStatus === "closed" && !isClosedStage(to)) {
    return "The job is closed, so its candidates can only be rejected or withdrawn.";
  }
  if (to === "hired") {
    return hireRefusal(from, context);
  }
  if (isClosedStage(from)) {
    return reopenRefusal(card, to, context);
  }
  const fromStep = stepOf(from);
  const toStep = stepOf(to);
  if (fromStep !== null && toStep !== null && Math.abs(toStep - fromStep) > 1) {
    return "Move one stage at a time.";
  }
  if (to === "offer" && !context.hr) {
    return "Only HR moves a candidate to Offer.";
  }
  if (from === "offer") {
    return context.hr ? "Withdraw the offer first." : "Only HR moves a candidate on from Offer.";
  }
  return "Your role does not allow this move.";
}

/** Only a hire reaches Hired: by HR, from an accepted offer, while the job is open. */
function hireRefusal(from: Stage, context: RefusalContext): string {
  if (from === "offer" && !context.hr) {
    return "Only HR hires a candidate.";
  }
  if (from === "offer" && context.jobStatus === "on_hold") {
    return "The job is on hold. Reopen it to hire.";
  }
  return "Hire from an accepted offer.";
}

/** A closed application goes back only to the stage it was closed from, and never straight to the other closed stage. */
function reopenRefusal(card: RefusalSubject, to: Stage, context: RefusalContext): string {
  if (isClosedStage(to)) {
    return "Reopen it first.";
  }
  const back = card.closedFrom ?? card.allowedMoves.find((move) => !isClosedStage(move.stage))?.stage ?? null;
  if (back === null) {
    return "It can only go back to the stage it was closed from.";
  }
  if (back !== to) {
    return `Reopen it to ${stageLabel(back)}, where it was closed.`;
  }
  // The right stage, but not this viewer's move to make.
  return to === "offer" && !context.hr ? "Only HR moves a candidate to Offer." : "Your role does not allow this move.";
}

/** "Moved Ira Kulkarni to Screening.": what the live region says after a move. */
export function moveAnnouncement(name: string, to: Stage): string {
  return `Moved ${name} to ${stageLabel(to)}.`;
}

/** "Ira Kulkarni stays in Applied. Move one stage at a time.": what the live region says when a drop is refused. */
export function refusalAnnouncement(name: string, from: Stage, reason: string): string {
  return `${name} stays in ${stageLabel(from)}. ${reason}`;
}

export const SOURCE_LABELS: Record<ApplicationSource, string> = {
  careers: "Careers page",
  referral: "Referral",
  sourced: "Sourced",
  agency: "Agency",
};

/** The resume's state on a card, in a word or two. */
export const RESUME_STATUS: Record<ParseStatus, { label: string; tone: Tone }> = {
  pending: { label: "Reading resume", tone: "neutral" },
  parsed: { label: "Resume read", tone: "success" },
  empty: { label: "No text in resume", tone: "warning" },
  encrypted: { label: "Resume locked", tone: "warning" },
  unreadable: { label: "Resume unreadable", tone: "warning" },
  timed_out: { label: "Resume unreadable", tone: "warning" },
};

export const OFFER_STATUS: Record<OfferStatus, { label: string; tone: Tone }> = {
  draft: { label: "Offer drafted", tone: "neutral" },
  sent: { label: "Offer sent", tone: "brand" },
  accepted: { label: "Offer accepted", tone: "success" },
  declined: { label: "Offer declined", tone: "danger" },
  withdrawn: { label: "Offer withdrawn", tone: "neutral" },
};
