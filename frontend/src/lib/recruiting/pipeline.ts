import { daysBetween } from "@/lib/people/dates";
import { wallClock } from "@/lib/time/calendar";

import { OFFER_STATUS, RESUME_STATUS, SOURCE_LABELS, isClosedStage, stageLabel } from "./stages";
import type { CandidateCard, PipelineView, Stage } from "./types";

/*
 * A job's board, worked out from its cards: which cards sit in which column
 * and in what order, which column is under the pointer, and the board as it
 * looks the moment a move is made (before the API has answered).
 */

/** The company's day, as the API's clock gives it: dates on the board are counted in the company's time zone. */
export interface CompanyDay {
  /** Today in the company, "YYYY-MM-DD". */
  today: string;
  /** The company's time zone, such as "Asia/Kolkata". */
  timeZone: string;
}

/** The company's day from the API's clock. */
export function companyDay(clock: { today: string; timeZone: string }): CompanyDay {
  return { today: clock.today, timeZone: clock.timeZone };
}

/** Longest in the stage first (they have waited longest), then by name, so the order never depends on who moved last. */
function byTimeInStage(a: CandidateCard, b: CandidateCard): number {
  return Date.parse(a.stageEnteredAt) - Date.parse(b.stageEnteredAt) || a.name.localeCompare(b.name) || a.id.localeCompare(b.id);
}

/** The cards in `stage`'s column, in the column's order. */
export function cardsIn(pipeline: PipelineView, stage: Stage): CandidateCard[] {
  return pipeline.cards.filter((card) => card.stage === stage).sort(byTimeInStage);
}

/** How many applications are closed (rejected or withdrawn), for the "Closed" switch. */
export function closedCount(pipeline: PipelineView): number {
  return pipeline.cards.filter((card) => isClosedStage(card.stage)).length;
}

export function findCard(pipeline: PipelineView, applicationId: string): CandidateCard | null {
  return pipeline.cards.find((card) => card.id === applicationId) ?? null;
}

/** A column's box on the page, measured as a drag starts. */
export interface ColumnBox {
  stage: Stage;
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** The column under a point (page coordinates, as the boxes are), or null when it is over none of them. */
export function columnAtPoint(boxes: readonly ColumnBox[], point: { x: number; y: number }): Stage | null {
  const hit = boxes.find((box) => point.x >= box.left && point.x <= box.right && point.y >= box.top && point.y <= box.bottom);
  return hit?.stage ?? null;
}

/**
 * The board the moment a move is made: the card in its new column, entered
 * at `at`, and waiting for the API (no further moves until it answers, since
 * its legal targets change with its stage). Moving a card to its own stage,
 * or a card not on the board, changes nothing.
 */
export function moveOnPipeline(pipeline: PipelineView, applicationId: string, to: Stage, at: string): PipelineView {
  const card = findCard(pipeline, applicationId);
  if (card === null || card.stage === to) {
    return pipeline;
  }
  const moved: CandidateCard = { ...card, stage: to, stageEnteredAt: at, allowedMoves: [], pending: true };
  return { ...pipeline, cards: pipeline.cards.map((candidate) => (candidate === card ? moved : candidate)) };
}

/** The board with the API's answer for one card (its new stage, version and legal targets). */
export function withCard(pipeline: PipelineView, card: CandidateCard): PipelineView {
  return { ...pipeline, cards: pipeline.cards.map((candidate) => (candidate.id === card.id ? card : candidate)) };
}

/** The company's date ("YYYY-MM-DD") at an instant: just after midnight in the office is already the next day. */
export function companyDateOf(timestamp: string, timeZone: string): string {
  return wallClock(timestamp, timeZone).date;
}

/** Whole days the card has been in its stage, counted in company dates (0 on the day it arrived). */
export function daysInStage(card: Pick<CandidateCard, "stageEnteredAt">, day: CompanyDay): number {
  return Math.max(0, daysBetween(companyDateOf(card.stageEnteredAt, day.timeZone), day.today));
}

/** "Today", "1 day", "12 days". */
export function daysText(days: number): string {
  if (days <= 0) {
    return "Today";
  }
  return days === 1 ? "1 day" : `${days} days`;
}

/** "12 Dec, 3:00 pm": an interview's start in company time. */
export function formatInterviewTime(startsAt: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone }).format(Date.parse(startsAt));
}

/**
 * Everything a card shows, in one sentence for screen readers: "In Screening
 * for 4 days. Referral. Resume read. Next interview 12 Dec, 3:00 pm. 2
 * scorecards. Offer sent."
 */
export function cardDescription(card: CandidateCard, day: CompanyDay): string {
  const days = daysInStage(card, day);
  const parts = [
    days === 0 ? `In ${stageLabel(card.stage)} since today.` : `In ${stageLabel(card.stage)} for ${daysText(days)}.`,
    `${SOURCE_LABELS[card.source]}.`,
    card.resumeStatus === null ? "No resume." : `${RESUME_STATUS[card.resumeStatus].label}.`,
    card.nextInterviewAt ? `Next interview ${formatInterviewTime(card.nextInterviewAt, day.timeZone)}.` : null,
    card.scorecards > 0 ? `${card.scorecards} ${card.scorecards === 1 ? "scorecard" : "scorecards"}.` : null,
    card.offerStatus ? `${OFFER_STATUS[card.offerStatus].label}.` : null,
    card.pending ? "Saving the move." : null,
  ];
  return parts.filter((part): part is string => part !== null).join(" ");
}
