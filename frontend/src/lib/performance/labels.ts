import type { CycleKind, CycleStatus, GoalScope, GoalStatus, Rating, ReviewStatus } from "./types";

/*
 * How the performance pages name things. Each status has a word and a tone;
 * the components add an icon, so no status is ever told by colour alone.
 */

export type Tone = "neutral" | "brand" | "success" | "warning" | "danger";

export const GOAL_STATUS: Record<GoalStatus, { label: string; tone: Tone }> = {
  active: { label: "Active", tone: "brand" },
  done: { label: "Done", tone: "success" },
  dropped: { label: "Dropped", tone: "neutral" },
};

export const REVIEW_STATUS: Record<ReviewStatus, { label: string; tone: Tone }> = {
  self_pending: { label: "Self review due", tone: "warning" },
  manager_pending: { label: "Manager review due", tone: "warning" },
  completed: { label: "Completed", tone: "success" },
};

export const CYCLE_STATUS: Record<CycleStatus, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "neutral" },
  active: { label: "Active", tone: "success" },
  closed: { label: "Closed", tone: "neutral" },
};

export const GOAL_SCOPE: Record<GoalScope, string> = {
  mine: "My goals",
  team: "My team",
  all: "Everyone",
};

export const CYCLE_KIND: Record<CycleKind, string> = {
  h1: "First half (January to June)",
  h2: "Second half (July to December)",
};

/** The five ratings, in words: the same scale for self and manager reviews. */
export const RATINGS: readonly { value: Rating; label: string }[] = [
  { value: 1, label: "Below expectations" },
  { value: 2, label: "Partly meets expectations" },
  { value: 3, label: "Meets expectations" },
  { value: 4, label: "Exceeds expectations" },
  { value: 5, label: "Far exceeds expectations" },
];

export function ratingLabel(rating: Rating): string {
  return RATINGS.find((item) => item.value === rating)?.label ?? String(rating);
}
