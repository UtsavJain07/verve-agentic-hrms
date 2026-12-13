import { isClosedStage, reasonLabel, stageLabel } from "./stages";
import type { TimelineEntryView, TimelineKind } from "./types";

/*
 * An application's timeline in words: one line per entry, newest first.
 */

const EVENTS: Record<Exclude<TimelineKind, "moved">, string> = {
  interview_scheduled: "Interview scheduled",
  interview_cancelled: "Interview cancelled",
  scorecard_submitted: "Scorecard submitted",
  offer_created: "Offer drafted",
  offer_sent: "Offer sent",
  offer_accepted: "Offer accepted",
  offer_declined: "Offer declined",
  offer_withdrawn: "Offer withdrawn",
};

/** "Moved from Applied to Screening", "Rejected: Skills do not match the role", "Reopened to Screening", "Offer sent". */
export function timelineText(entry: TimelineEntryView): string {
  if (entry.kind !== "moved") {
    return EVENTS[entry.kind];
  }
  const { from, to } = entry;
  if (to === null) {
    return "Moved";
  }
  if (isClosedStage(to)) {
    return entry.reason ? `${stageLabel(to)}: ${reasonLabel(to, entry.reason)}` : stageLabel(to);
  }
  if (from !== null && isClosedStage(from)) {
    return `Reopened to ${stageLabel(to)}`;
  }
  if (to === "hired") {
    return "Hired";
  }
  return from === null ? `Added to ${stageLabel(to)}` : `Moved from ${stageLabel(from)} to ${stageLabel(to)}`;
}

/** Newest first; entries at the same moment keep the API's order. */
export function newestFirst(entries: readonly TimelineEntryView[]): TimelineEntryView[] {
  return entries
    .map((entry, index) => ({ entry, index }))
    .sort((a, b) => Date.parse(b.entry.at) - Date.parse(a.entry.at) || a.index - b.index)
    .map(({ entry }) => entry);
}
