import { goalProgress, keyResultProgress } from "./progress";
import type {
  Candidate,
  CycleKind,
  CycleStatus,
  CycleView,
  GoalStatus,
  GoalView,
  KeyResultView,
  Level,
  NineBoxBoard,
  Placement,
  PersonView,
  Rating,
  ReviewStatus,
  ReviewView,
  WrittenReview,
} from "./types";

/*
 * From the API's answers to the pages' view models. Each "source" below
 * lists exactly the fields a view reads, named as the API names them; the
 * generated schema types fit them as long as those fields exist.
 */

type Decimal = string | number;

/** A person as the API refers to them (an employee card, or a smaller reference). */
export interface PersonSource {
  id: string;
  name: string;
  tile_color?: string | null;
  title?: string | null;
  department?: { name: string } | null;
}

export interface KeyResultSource {
  id: string;
  title: string;
  start_value: Decimal;
  target_value: Decimal;
  current_value: Decimal;
  unit?: string | null;
  sort_order?: number;
  /** Worked out by the API on read; computed here when it is missing. */
  progress?: Decimal | null;
  version: number;
}

export interface GoalSource {
  id: string;
  employee: PersonSource;
  cycle_id?: string | null;
  title: string;
  description?: string | null;
  status: GoalStatus;
  due_on?: string | null;
  progress?: Decimal | null;
  key_results: KeyResultSource[];
  can_edit: boolean;
  version: number;
}

export interface CycleSource {
  id: string;
  name: string;
  kind: CycleKind;
  year: number;
  starts_on: string;
  ends_on: string;
  self_due: string;
  manager_due: string;
  status: CycleStatus;
  version: number;
}

export interface ReviewSource {
  id: string;
  cycle_id: string;
  employee: PersonSource;
  reviewer?: PersonSource | null;
  status: ReviewStatus;
  self_rating?: number | null;
  self_text?: string | null;
  self_submitted_at?: string | null;
  manager_rating?: number | null;
  manager_text?: string | null;
  manager_submitted_at?: string | null;
  can_submit_self: boolean;
  can_submit_manager: boolean;
  version: number;
}

export interface PlacementSource {
  employee: PersonSource;
  performance: number;
  potential: number;
  version: number;
  can_place: boolean;
}

export interface CandidateSource {
  employee: PersonSource;
  suggested_performance?: number | null;
  can_place: boolean;
}

export interface NineBoxSource {
  placements: PlacementSource[];
  unplaced: CandidateSource[];
}

export function toPersonView(person: PersonSource): PersonView {
  return {
    id: person.id,
    name: person.name,
    tileColor: person.tile_color ?? "",
    title: person.title ?? null,
    department: person.department?.name ?? null,
  };
}

export function asRating(value: number | null | undefined): Rating | null {
  return value === 1 || value === 2 || value === 3 || value === 4 || value === 5 ? value : null;
}

export function asLevel(value: number | null | undefined): Level | null {
  return value === 1 || value === 2 || value === 3 ? value : null;
}

function percent(value: Decimal | null | undefined, fallback: number): number {
  if (value === null || value === undefined) {
    return fallback;
  }
  const number = Number(value);
  return Number.isFinite(number) ? Math.min(100, Math.max(0, number)) : fallback;
}

export function toKeyResultView(source: KeyResultSource): KeyResultView {
  return {
    id: source.id,
    title: source.title,
    start: Number(source.start_value),
    target: Number(source.target_value),
    current: Number(source.current_value),
    unit: source.unit?.trim() ? source.unit.trim() : null,
    progress: percent(source.progress, keyResultProgress(source.start_value, source.target_value, source.current_value)),
    version: source.version,
  };
}

/** `cycleNames` maps cycle ids to names such as "H2 2026", for the cycle chip on each card. */
export function toGoalView(source: GoalSource, cycleNames: ReadonlyMap<string, string> = new Map()): GoalView {
  const keyResults = [...source.key_results].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)).map(toKeyResultView);
  const cycleId = source.cycle_id ?? null;
  return {
    id: source.id,
    owner: toPersonView(source.employee),
    title: source.title,
    description: source.description?.trim() ? source.description : null,
    status: source.status,
    dueOn: source.due_on ?? null,
    cycleId,
    cycleName: cycleId === null ? null : (cycleNames.get(cycleId) ?? null),
    progress: percent(
      source.progress,
      goalProgress(source.key_results.map((keyResult) => ({ start: keyResult.start_value, target: keyResult.target_value, current: keyResult.current_value }))),
    ),
    keyResults,
    canEdit: source.can_edit,
    version: source.version,
  };
}

/**
 * A goal after a check-in, before the API answers: the key result's new
 * value and the progress it means, for the key result and its goal.
 */
export function withCheckIn(goal: GoalView, keyResultId: string, current: number): GoalView {
  const keyResults = goal.keyResults.map((keyResult) =>
    keyResult.id === keyResultId ? { ...keyResult, current, progress: keyResultProgress(keyResult.start, keyResult.target, current) } : keyResult,
  );
  return { ...goal, keyResults, progress: goalProgress(keyResults) };
}

export function toCycleView(source: CycleSource): CycleView {
  return {
    id: source.id,
    name: source.name,
    kind: source.kind,
    year: source.year,
    startsOn: source.starts_on,
    endsOn: source.ends_on,
    selfDue: source.self_due,
    managerDue: source.manager_due,
    status: source.status,
    version: source.version,
  };
}

function writtenReview(rating: number | null | undefined, text: string | null | undefined, submittedAt: string | null | undefined): WrittenReview | null {
  const value = asRating(rating);
  return value !== null && text != null && submittedAt != null ? { rating: value, text, submittedAt } : null;
}

export function toReviewView(source: ReviewSource): ReviewView {
  return {
    id: source.id,
    cycleId: source.cycle_id,
    employee: toPersonView(source.employee),
    reviewer: source.reviewer ? toPersonView(source.reviewer) : null,
    status: source.status,
    self: writtenReview(source.self_rating, source.self_text, source.self_submitted_at),
    manager: writtenReview(source.manager_rating, source.manager_text, source.manager_submitted_at),
    canSubmitSelf: source.can_submit_self,
    canSubmitManager: source.can_submit_manager,
    version: source.version,
  };
}

/** The 9-box as the board draws it; rows with a level outside 1–3 are left out rather than misplaced. */
export function toNineBoxBoard(source: NineBoxSource): NineBoxBoard {
  const placed: Placement[] = [];
  for (const placement of source.placements) {
    const performance = asLevel(placement.performance);
    const potential = asLevel(placement.potential);
    if (performance !== null && potential !== null) {
      placed.push({ person: toPersonView(placement.employee), performance, potential, version: placement.version, canPlace: placement.can_place });
    }
  }
  const unplaced: Candidate[] = source.unplaced.map((candidate) => ({
    person: toPersonView(candidate.employee),
    suggested: asLevel(candidate.suggested_performance),
    canPlace: candidate.can_place,
  }));
  return { placed, unplaced };
}
