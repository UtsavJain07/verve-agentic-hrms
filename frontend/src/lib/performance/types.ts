/*
 * The performance pages' own view of goals, reviews, cycles and the 9-box.
 * Components take these small shapes as props; lib/performance/mappers.ts
 * builds them from the API's answers, so the components never depend on how
 * the API happens to name a field.
 */

export type GoalStatus = "active" | "done" | "dropped";
export type ReviewStatus = "self_pending" | "manager_pending" | "completed";
export type CycleStatus = "draft" | "active" | "closed";
export type CycleKind = "h1" | "h2";
export type Rating = 1 | 2 | 3 | 4 | 5;
/** A 9-box axis: 1 low, 2 moderate, 3 high. */
export type Level = 1 | 2 | 3;
/** Whose goals a list shows: the viewer's, their reports' (down the line), or everyone's (HR and admins). */
export type GoalScope = "mine" | "team" | "all";
/** Which reviews of a cycle a list shows: the viewer's own, the ones they write, their reports', or all (HR and admins). */
export type ReviewScope = "mine" | "to_write" | "team" | "all";

/** Someone as the talent pages show them: a tile, a name and, where known, a title and department. */
export interface PersonView {
  id: string;
  name: string;
  /** The avatar tile's colour (#rrggbb); a neutral tile is drawn when it is empty. */
  tileColor: string;
  title: string | null;
  department: string | null;
}

export interface KeyResultView {
  id: string;
  title: string;
  start: number;
  target: number;
  current: number;
  unit: string | null;
  /** Percent, one decimal, 0–100. */
  progress: number;
  /** For If-Match on a check-in. */
  version: number;
}

export interface GoalView {
  id: string;
  owner: PersonView;
  title: string;
  description: string | null;
  status: GoalStatus;
  /** "YYYY-MM-DD", or null when the goal has no due date. */
  dueOn: string | null;
  cycleId: string | null;
  /** "H2 2026", or null when the goal belongs to no cycle (or the cycle is unknown). */
  cycleName: string | null;
  /** Percent, one decimal, 0–100. */
  progress: number;
  keyResults: KeyResultView[];
  /** Whether the viewer may edit it and check in on its key results; the API decides. */
  canEdit: boolean;
  version: number;
}

export interface WrittenReview {
  rating: Rating;
  text: string;
  /** ISO timestamp. */
  submittedAt: string;
}

export interface ReviewView {
  id: string;
  cycleId: string;
  employee: PersonView;
  /** Null for the people at the top: HR reviews them. */
  reviewer: PersonView | null;
  status: ReviewStatus;
  self: WrittenReview | null;
  manager: WrittenReview | null;
  /** Whether the viewer may submit the self review now (it is theirs, it is due, and the cycle is active). */
  canSubmitSelf: boolean;
  /** Whether the viewer may submit the assessment now (they are its reviewer, or HR standing in). */
  canSubmitManager: boolean;
  version: number;
}

export interface CycleView {
  id: string;
  name: string;
  kind: CycleKind;
  year: number;
  startsOn: string;
  endsOn: string;
  selfDue: string;
  managerDue: string;
  status: CycleStatus;
  version: number;
}

export interface Placement {
  person: PersonView;
  performance: Level;
  potential: Level;
  /** For If-Match; null while a first placement is on its way to the API. */
  version: number | null;
  /** Whether the viewer may move them; the API decides (admins only look, outside their own team). */
  canPlace: boolean;
}

export interface Candidate {
  person: PersonView;
  /** Performance suggested by a completed manager rating (1–2 → low, 3 → moderate, 4–5 → high). */
  suggested: Level | null;
  /** Whether the viewer may place them; the API decides. */
  canPlace: boolean;
}

export interface NineBoxBoard {
  placed: Placement[];
  unplaced: Candidate[];
}
